# -*- coding: utf-8 -*-
"""
Cynosure 2025 — Secure Event Portal (Live Messaging + Category-Smart Forms + CSV Export)
Run:  streamlit run cynosure_app_live.py

Features:
- Category-specific participant forms that remember inputs per category & per event.
- WhatsApp-like live messaging (auto-refresh) in a separate Messages tab.
- Participant details dropdown under each event card; per-row quick remove (admin).
- Timeline in chronological order with status badges.
- Search by events or by participant name → shows matched events; admin can remove from search results.
- Admin data export to CSV matching brochure/PDF headers exactly.
- ICS download for calendar.
"""
import json, re, io, time
from datetime import datetime, timedelta
from pathlib import Path

import streamlit as st
import pandas as pd

APP_TITLE = "Cynosure 2025 — Secure Event Portal"

# --------------------- Utils ---------------------
def norm(s: str) -> str:
    if not s:
        return ""
    s = s.strip()
    s = re.sub(r"\s+", " ", s)
    return s

def lnorm(s: str) -> str:
    return norm(s).lower()

def ekey(name: str) -> str:
    return lnorm(name)

def nkey(name: str) -> str:
    return lnorm(name)

def scoped_key(scope: str, ev_name: str, suffix: str) -> str:
    return f"{scope}::{ekey(ev_name)}::{suffix}"

# --------------------- Data ---------------------
APP_DIR = Path(__file__).parent
DATA_PATH = APP_DIR / "cynosure_events.json"
STORE_PATH = APP_DIR / "participants_store.json"

DEFAULT_STORE = {
    "participants": [],
    "messages": [],
    "completions": [],
    "sessions": [],
    "event_meta": {},
    "updated_at": ""
}

def safe_load_json(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default

def load_events():
    if not DATA_PATH.exists():
        st.error("Missing file: cynosure_events.json (place it next to this .py)")
        st.stop()
    data = safe_load_json(DATA_PATH, {"events": []})
    events = data.get("events", [])
    for ev in events:
        ev.setdefault("name", "")
        ev.setdefault("category", "")
        ev.setdefault("age_category", "")
        ev.setdefault("date", "")
        ev.setdefault("time", "")
        ev.setdefault("venue", "")
        ev.setdefault("teacher_in_charge", "")
        ev.setdefault("brochure_block", "")
        ev.setdefault("date_info_duty", "")
    return events

def load_store():
    if not STORE_PATH.parent.exists():
        STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not STORE_PATH.exists():
        STORE_PATH.write_text(json.dumps(DEFAULT_STORE, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        s = json.loads(STORE_PATH.read_text(encoding="utf-8"))
    except Exception:
        s = dict(DEFAULT_STORE)

    s.setdefault("participants", [])
    s.setdefault("messages", [])
    s.setdefault("completions", [])
    s.setdefault("sessions", [])
    s.setdefault("event_meta", {})
    s.setdefault("updated_at", "")

    changed = False
    for p in s["participants"]:
        if "name_key" not in p:
            p["name_key"] = nkey(p.get("name", "")); changed = True
        if "event_key" not in p:
            p["event_key"] = ekey(p.get("event", "")); changed = True
        p.setdefault("phone", ""); p.setdefault("email", ""); p.setdefault("grade", ""); p.setdefault("subcat", "")
    for m in s["messages"]:
        m.setdefault("to_key", nkey(m.get("to", "")))
        m.setdefault("from_key", nkey(m.get("from", "")))
        m.setdefault("event_key", ekey(m.get("event", "")))
        m.setdefault("to_role", "participant")
        m.setdefault("timestamp", datetime.now().isoformat())
    if changed:
        save_store(s)
    return s

def save_store(s):
    s["updated_at"] = datetime.now().isoformat()
    STORE_PATH.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")

EVENTS = load_events()
EVENTS_BY_KEY = {ekey(ev["name"]): ev for ev in EVENTS}

# Optional seed to make login demo possible
def maybe_seed_participant():
    s = load_store()
    if not s["participants"] and EVENTS:
        demo = {
            "event": EVENTS[0]["name"],
            "event_key": ekey(EVENTS[0]["name"]),
            "name": "Demo User",
            "name_key": nkey("Demo User"),
            "phone": "",
            "email": "",
            "grade": "11 A",
            "subcat": "General"
        }
        s["participants"].append(demo)
        save_store(s)
maybe_seed_participant()

# --------------------- Time helpers ---------------------
def parse_time_token(tok: str):
    if not tok:
        return None
    s = tok.strip()
    s = s.replace("A.M.", "AM").replace("P.M.", "PM").replace("NOON", "12:00 PM").replace("Noon", "12:00 PM")
    s = re.sub(r"(?<=\d)\s*(AM|PM)$", r" \1", s)
    for fmt in ("%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(s, fmt).time()
        except Exception:
            pass
    return None

def parse_datetime_fields(ev: dict):
    text_date = ev.get("date") or ev.get("date_info_duty", "")
    text_time = ev.get("time", "")
    up_date = (text_date or "").upper()

    start_day = end_day = None
    if "FRIDAY" in up_date or "26" in up_date:
        start_day = "2025-09-26"
    if "SATURDAY" in up_date or "27" in up_date:
        if start_day:
            end_day = "2025-09-27"
        else:
            start_day = "2025-09-27"
    if "BOTH" in up_date or "26TH & 27TH" in up_date or "26 AND 27" in up_date:
        start_day, end_day = "2025-09-26", "2025-09-27"

    tpat = re.compile(r"(\d{1,2}:\d{2}\s*(?:A\.M\.|P\.M\.|AM|PM|Noon|NOON)|\d{1,2}\s*(?:A\.M\.|P\.M\.|AM|PM))")
    matches = [m.group(1) for m in tpat.finditer(text_time or "")]
    stime = parse_time_token(matches[0]) if len(matches) >= 1 else None
    etime = parse_time_token(matches[1]) if len(matches) >= 2 else None

    sdt = edt = None
    if start_day and stime:
        sdt = datetime.strptime(start_day, "%Y-%m-%d").replace(hour=stime.hour, minute=stime.minute)
    elif start_day:
        sdt = datetime.strptime(start_day, "%Y-%m-%d").replace(hour=9, minute=0)

    if end_day and etime:
        edt = datetime.strptime(end_day, "%Y-%m-%d").replace(hour=etime.hour, minute=etime.minute)
    elif sdt and etime:
        edt = sdt.replace(hour=etime.hour, minute=etime.minute)
    elif sdt:
        edt = sdt + timedelta(hours=2)

    return sdt, edt

def status_badge(sdt, edt):
    now = datetime.now()
    if not sdt:
        return "⏱️ Time TBD"
    if now < sdt:
        delta = sdt - now
        d = delta.days
        h = delta.seconds // 3600
        m = (delta.seconds % 3600) // 60
        if d > 0:
            return f"🕒 Starts in {d}d {h}h {m}m"
        return f"🕒 Starts in {h}h {m}m"
    if edt and now > edt:
        return "✅ Completed"
    return "🔴 On-going"

# --------------------- Store helpers ---------------------
def upsert_session(name: str, role: str):
    s = load_store()
    now = datetime.now().isoformat()
    nk = nkey(name)
    for row in s.get("sessions", []):
        if row.get("name_key") == nk:
            row["name"] = name
            row["role"] = role
            row["last_seen"] = now
            save_store(s); return
    s.setdefault("sessions", []).append({"name": name, "name_key": nk, "role": role, "last_seen": now})
    save_store(s)

def send_message(to_name, from_name, ev_name, text, to_role):
    text = (text or "").strip()
    if not text:
        return
    s = load_store()
    s["messages"].append({
        "to": to_name,
        "to_key": nkey(to_name),
        "from": from_name,
        "from_key": nkey(from_name),
        "event": ev_name,
        "event_key": ekey(ev_name),
        "to_role": to_role,  # "participant" or "admin"
        "text": text,
        "timestamp": datetime.now().isoformat()
    })
    save_store(s)

def event_participants(ev_name, subcat="All"):
    s = load_store()
    evk = ekey(ev_name)
    rows = [p for p in s["participants"] if p.get("event_key") == evk]
    if subcat != "All":
        rows = [p for p in rows if (p.get("subcat") or "General") == subcat]
    rows.sort(key=lambda p: (p.get("subcat") or "General", p.get("name", "").lower()))
    return rows

def upsert_participant(ev_name, name, phone, email, grade, subcat):
    s = load_store()
    evk, nk = ekey(ev_name), nkey(name)
    sc = "" if subcat == "General" else subcat
    for p in s["participants"]:
        if p["event_key"] == evk and p["name_key"] == nk and (p.get("subcat") or "") == sc:
            p.update({"name": name.strip(), "phone": phone.strip(), "email": email.strip(), "grade": grade.strip(), "subcat": sc})
            save_store(s); return
    s["participants"].append({
        "event": ev_name, "event_key": evk,
        "name": name.strip(), "name_key": nk,
        "phone": phone.strip(), "email": email.strip(),
        "grade": grade.strip(), "subcat": sc
    })
    save_store(s)

def remove_participant(ev_name, name, subcat_display):
    s = load_store()
    evk, nk = ekey(ev_name), nkey(name)
    sc = "" if subcat_display == "General" else subcat_display
    s["participants"] = [p for p in s["participants"] if not (p["event_key"] == evk and p["name_key"] == nk and (p.get("subcat") or "") == sc)]
    save_store(s)

def remove_participant_exact(ev_name, name, subcat_display):
    """Remove a single participant by exact event + name + subcategory (General allowed)."""
    s = load_store()
    evk, nk = ekey(ev_name), nkey(name)
    sc = "" if (subcat_display or "General") == "General" else subcat_display
    new_rows = []
    removed = False
    for row in s["participants"]:
        if row["event_key"] == evk and row["name_key"] == nk and (row.get("subcat") or "") == sc and not removed:
            removed = True
            continue
        new_rows.append(row)
    s["participants"] = new_rows
    save_store(s)
    return removed

def get_thread(ev_key, participant_nkey):
    msgs = load_store()["messages"]
    th = [m for m in msgs if m.get("event_key") == ev_key and (m.get("to_key") == participant_nkey or m.get("from_key") == participant_nkey)]
    th.sort(key=lambda x: x["timestamp"])
    return th

# --------------------- Streamlit App ---------------------
st.set_page_config(page_title=APP_TITLE, layout="wide")
st.title(APP_TITLE)
st.caption("🔐 Participants must already be added by Admin. Case-insensitive login.")

st.markdown("""
<style>
.chat-wrap {display:flex; flex-direction:column; gap:0.35rem; margin-top:0.25rem;}
.msg {max-width: 85%; padding:0.6rem 0.8rem; border-radius: 12px; border:1px solid rgba(0,0,0,0.08);}
.msg.me {align-self:flex-end; background:#e6f2ff;}
.msg.them {align-self:flex-start; background:#f5f5f5;}
.msg small{ display:block; opacity:0.6; margin-top:0.2rem; font-size:0.75rem;}
.part-row {padding:0.4rem 0.5rem; border-bottom:1px dashed rgba(0,0,0,0.1);}
.part-row:hover {background:rgba(0,0,0,0.03);}
</style>
""", unsafe_allow_html=True)

# Login
mode = st.radio("Login as", ["Participant", "Admin"], horizontal=True)
authorized = False
is_admin = False
current_user = None
admin_name = None

if mode == "Admin":
    pwd = st.text_input("Admin password", type="password")
    if pwd == "vxxxk":
        admin_name = st.text_input("Admin full name").strip()
        if admin_name:
            is_admin = True; authorized = True
            upsert_session(admin_name, "admin")
            st.success(f"Hello {admin_name}! Admin mode enabled.")
    elif pwd:
        st.error("Incorrect password.")
else:
    cand = st.text_input("Participant full name (must already be saved)").strip()
    if cand:
        nk = nkey(cand)
        exists = any(p for p in load_store()["participants"] if p.get("name_key") == nk)
        if exists:
            authorized = True; current_user = cand
            upsert_session(cand, "participant")
            my_ev_keys = [p["event_key"] for p in load_store()["participants"] if p["name_key"] == nk]
            soon = None
            for ek in my_ev_keys:
                ev = EVENTS_BY_KEY.get(ek)
                if not ev: continue
                sd, ed = parse_datetime_fields(ev)
                if sd and (soon is None or sd < soon[0]): soon = (sd, ed, ev)
            if soon:
                sd, ed, ev = soon
                now = datetime.now()
                if ed and now > ed:
                    st.info(f"Hello {cand}, your event **{ev['name']}** is completed.")
                elif sd and now < sd:
                    d = sd - now
                    st.info(f"Hello {cand}, your event **{ev['name']}** starts in {d.days}d {int(d.seconds//3600)}h {int((d.seconds%3600)//60)}m.")
                else:
                    st.info(f"Hello {cand}, your event **{ev['name']}** is on-going.")
        else:
            st.error("Name not found. Ask Admin to add you to an event first.")

if not authorized:
    st.stop()

# -------------- Renderers --------------
def ics_bytes_for_event(ev, sdt, edt):
    def fmt(dt): return dt.strftime("%Y%m%dT%H%M%S")
    uid = f"{ekey(ev['name'])}@cynosure"
    block = ev.get("brochure_block","")
    body = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Cynosure//EN\nBEGIN:VEVENT\nUID:"+uid+"\nSUMMARY:"+ev['name']+"\n"
    if sdt: body += "DTSTART:"+fmt(sdt)+"\n"
    if edt: body += "DTEND:"+fmt(edt)+"\n"
    if ev.get("venue"): body += "LOCATION:"+ev['venue']+"\n"
    body += "DESCRIPTION:"+block.replace("\n", " \\n ")[:1800]+"\nEND:VEVENT\nEND:VCALENDAR"
    return body.encode("utf-8")

def brochure_categories(ev) -> list:
    blk = ev.get("brochure_block", "") or ""
    found = []
    for line in blk.splitlines():
        m = re.search(r"(Category\s*\d+\s*\([^\)]+\)|Category\s*[:\-]\s*(.+))", line, flags=re.IGNORECASE)
        if m:
            val = line.strip()
            if val and val not in found:
                found.append(val)
    return found

def render_event_card(ev: dict, scope: str, is_admin=False, participant_name: str=None, admin_name: str=None):
    K = lambda suffix: scoped_key(scope, ev["name"], suffix)

    sdt, edt = parse_datetime_fields(ev)
    with st.container(border=True):
        st.markdown(f"### {ev['name']}")
        c1, c2, c3 = st.columns(3)
        with c1:
            st.write(f"**Category:** {ev.get('category','')}")
            st.write(f"**Age:** {ev.get('age_category','')}")
        with c2:
            if ev.get("date") or ev.get("date_info_duty"):
                st.write(f"**Date:** {ev.get('date') or ev.get('date_info_duty','')}")
            if ev.get("time"):
                st.write(f"**Time:** {ev.get('time')}")
            if ev.get("venue"):
                st.write(f"**Venue:** {ev.get('venue')}")
        with c3:
            st.write(f"**Teacher:** {ev.get('teacher_in_charge','')}")
            st.write(status_badge(sdt, edt))

        with st.expander("Brochure (word-for-word)"):
            st.code(ev.get("brochure_block","(Not found in brochure)"))
            st.download_button("➕ Add to Calendar (.ics)", ics_bytes_for_event(ev, sdt, edt),
                               file_name=f"{ev['name']}.ics", mime="text/calendar", key=K("ics"))

        st.divider()

        # ----- Category detection & management -----
        store = load_store()
        meta = store.get("event_meta", {}).get(ev["name"], {"subcategories": []})
        auto_cats = brochure_categories(ev)
        if is_admin and auto_cats and not meta.get("subcategories"):
            st.info("Brochure-detected categories: " + ", ".join(auto_cats))
            if st.button("Import brochure categories", key=K("importcats")):
                s = load_store()
                s.setdefault("event_meta", {}).setdefault(ev["name"], {"subcategories": []})
                for c in auto_cats:
                    if c not in s["event_meta"][ev["name"]]["subcategories"]:
                        s["event_meta"][ev["name"]]["subcategories"].append(c)
                save_store(s)
                meta = s["event_meta"][ev["name"]]

        subcats = ["General"] + meta.get("subcategories", [])

        st.subheader("Participants")
        colf, colm = st.columns([1,1])
        with colf:
            sub_filter = st.selectbox("Filter by category", ["All"] + subcats, key=K("flt_cat"))
        with colm:
            if is_admin:
                with st.expander("Manage categories"):
                    new_sc = st.text_input("Add category", key=K("addcat")).strip()
                    cA, cB = st.columns([1,1])
                    if cA.button("Add", key=K("btn_addcat")) and new_sc and new_sc not in subcats:
                        s = load_store()
                        s.setdefault("event_meta", {}).setdefault(ev["name"], {"subcategories": []})
                        s["event_meta"][ev["name"]]["subcategories"].append(new_sc)
                        save_store(s); st.success("Category added.")
                        subcats.append(new_sc)
                    if meta.get("subcategories"):
                        rm = cB.selectbox("Remove category", ["--"] + meta["subcategories"], key=K("rmsc"))
                        if rm != "--" and st.button(f"Confirm remove {rm}", key=K("rmgo")):
                            s = load_store()
                            s["event_meta"][ev["name"]]["subcategories"] = [x for x in meta["subcategories"] if x != rm]
                            save_store(s); st.warning(f"Removed {rm}")

        plist = event_participants(ev["name"], sub_filter)

        # ----- Category-smart (persistent) forms -----
        if is_admin:
            st.markdown("**Add / Update a participant** *(fields persist per category)*")

            sc_single = st.selectbox("Category for the form", subcats, key=K("one_cat_selector"))

            with st.form(K("form_one")):
                key_prefix = f"{K('one')}/{lnorm(sc_single)}"
                # Ensure defaults exist once per category
                ss_prefix = f"{key_prefix}::"
                for field in ["name","phone","email","grade"]:
                    k = ss_prefix + field
                    if k not in st.session_state:
                        st.session_state[k] = ""
                pname = st.text_input("Full name", key=f"{key_prefix}::name")
                phone = st.text_input("Phone", key=f"{key_prefix}::phone")
                email = st.text_input("Email ID", key=f"{key_prefix}::email")
                grade = st.text_input("Grade / Std (e.g., 11 A)", key=f"{key_prefix}::grade")
                saved = st.form_submit_button("Save / Update")
            if saved and pname.strip():
                upsert_participant(ev["name"], pname, phone, email, grade, sc_single)
                st.success(f"Saved participant in '{sc_single}'.")

            st.markdown("**Bulk add** *(also persists per category)*")
            if K("rows") not in st.session_state:
                st.session_state[K("rows")] = 1
            cA, cB, _ = st.columns([1,1,6])
            if cA.button("➕ Add row", key=K("plus")):
                st.session_state[K("rows")] += 1
            if cB.button("➖ Remove row", key=K("minus")):
                st.session_state[K("rows")] = max(1, st.session_state[K("rows")] - 1)

            nrows = st.session_state[K("rows")]
            bucket = []
            for i in range(nrows):
                with st.expander(f"Row #{i+1} — {ev['name']} ({sc_single})"):
                    bpref = f"{K('bulk')}/{lnorm(sc_single)}/{i}"
                    bn = st.text_input("Full name", key=f"{bpref}::name")
                    bp = st.text_input("Phone", key=f"{bpref}::phone")
                    be = st.text_input("Email", key=f"{bpref}::email")
                    bg = st.text_input("Grade", key=f"{bpref}::grade")
                    bucket.append((bn, bp, be, bg, sc_single))
            if st.button("Save all", key=K("saveall")):
                cnt = 0
                for (bn, bp, be, bg, bs) in bucket:
                    if bn and bn.strip():
                        upsert_participant(ev["name"], bn, bp, be, bg, bs); cnt += 1
                st.success(f"Saved {cnt} participant(s).")

            if plist:
                with st.expander("Remove a participant (precise)"):
                    rm = st.selectbox("Pick name", ["--"] + [p["name"] for p in plist], key=K("rm"))
                    if rm != "--":
                        cats_for = sorted({(p.get('subcat') or 'General') for p in plist if p['name']==rm})
                        rm_sc = st.selectbox("Subcategory", cats_for)
                        if st.button("Confirm remove", key=K("rm_go")):
                            if remove_participant_exact(ev['name'], rm, rm_sc):
                                st.warning(f"Removed {rm} [{rm_sc}]")
                            else:
                                st.info("No matching entry found.")
        else:
            st.info("Only admins can edit participants.")

        # ----- Roster & per-participant quick thread -----
        for idx, p in enumerate(plist, start=1):
            c1, c2, c3, c4 = st.columns([2,2,1,3])
            with c1:
                st.write(f"{idx}. **{p['name']}** — _{p.get('subcat') or 'General'}_")
                st.caption(f"Grade: {p.get('grade','')}")
            with c2:
                st.write(p.get("phone","")); st.caption(p.get("email",""))
            with c3:
                if is_admin and st.button("Chat", key=K(f"chatbtn_{idx}")):
                    st.session_state[K(f"open_thread_{idx}")] = True
                if is_admin and st.button("✖", key=K(f"rmrow_{idx}")):
                    scdisp = p.get('subcat') or 'General'
                    if remove_participant_exact(ev['name'], p['name'], scdisp):
                        st.warning(f"Removed {p['name']} [{scdisp}]")
            with c4:
                thread = get_thread(ekey(ev["name"]), p["name_key"])
                if thread:
                    last = thread[-1]
                    st.caption(f"Last: {last['from']}: {last['text'][:60]}{'...' if len(last['text'])>60 else ''}")

            open_key = st.session_state.get(K(f"open_thread_{idx}"), False)
            is_self = participant_name and nkey(participant_name) == p["name_key"]
            if open_key or is_self:
                with st.expander(f"Thread with {p['name']} — {ev['name']}"):
                    thread = get_thread(ekey(ev["name"]), p["name_key"])
                    st.markdown('<div class="chat-wrap">', unsafe_allow_html=True)
                    if not thread:
                        st.caption("No messages yet.")
                    else:
                        for m in thread:
                            me = (is_admin and nkey(admin_name or "") == m["from_key"]) or (not is_admin and p["name_key"] == m["from_key"])
                            who = "me" if me else "them"
                            st.markdown(f'<div class="msg {who}">{m["text"]}<small>{m["from"]} • {m["timestamp"]}</small></div>', unsafe_allow_html=True)
                    st.markdown('</div>', unsafe_allow_html=True)

                    if is_self:
                        msg = st.text_area("Your message to Admins", key=K(f"pmsg_{idx}"))
                        if st.button("Send", key=K(f"psend_{idx}")) and (msg or '').strip():
                            send_message("Admins", participant_name, ev["name"], (msg or '').strip(), to_role="admin")
                            st.success("Sent.")
                    if is_admin and admin_name:
                        reply = st.text_area("Admin message", key=K(f"amsg_{idx}"))
                        if st.button("Send to participant", key=K(f"asend_{idx}")) and (reply or '').strip():
                            send_message(p["name"], admin_name, ev["name"], (reply or '').strip(), to_role="participant")
                            st.success("Sent.")
                            st.session_state[K(f"open_thread_{idx}")] = False

        # ----- Participant's quick control -----
        if participant_name:
            my_rows = [p for p in event_participants(ev["name"]) if p["name_key"] == nkey(participant_name)]
            if my_rows:
                st.subheader("Your Event Control")
                now = datetime.now()
                if sdt and now >= sdt and (not edt or now <= edt + timedelta(hours=1)):
                    atv = st.checkbox("I am at the venue", key=K("venue"))
                    if st.button("Mark event completed", key=K("done")):
                        s = load_store()
                        s["completions"].append({
                            "event": ev["name"],
                            "event_key": ekey(ev["name"]),
                            "name": participant_name,
                            "name_key": nkey(participant_name),
                            "timestamp": datetime.now().isoformat(),
                            "at_venue": bool(atv)
                        })
                        save_store(s); st.success("Marked completed.")
                else:
                    if sdt:
                        mins = int((sdt - now).total_seconds() // 60)
                        if 0 < mins <= 30: st.warning("⏰ Your event starts in 30 minutes or less.")
                        if 0 < mins <= 10: st.error("⏰ Your event starts in 10 minutes — are you at the venue?")

# -------------- Tabs --------------
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(["🔎 Search", "🗓️ Timeline", "🧑‍🎓 Your Events", "💬 Messages (Live)", "🟢 Online", "🗂️ Admin Data"])

# --- Search ---
with tab1:
    kind = st.radio("Search for", ["Events","Participants"], horizontal=True, key="search_kind")
    if kind == "Events":
        q = st.text_input("Search events / teachers / keywords", key="search_events_q")
        cats = ["All"] + sorted({ev.get("category","") for ev in EVENTS})
        c1, c2 = st.columns([1,1])
        with c1: pick_cat = st.selectbox("Filter by category", cats, key="flt_cat_global")
        with c2: pick_day = st.selectbox("Filter by day", ["All","Day 1 (Fri 26 Sep)","Day 2 (Sat 27 Sep)"], key="flt_day_global")
        nq = lnorm(q or "")
        res = []
        for ev in EVENTS:
            hay = " ".join([
                ev.get("name",""), ev.get("category",""), ev.get("age_category",""),
                ev.get("teacher_in_charge",""), ev.get("brochure_block","")
            ]).lower()
            ok = True if not nq else all(tok in hay for tok in nq.split())
            if pick_cat != "All": ok &= (ev.get("category","") == pick_cat)
            if pick_day != "All":
                ds = (ev.get("date") or ev.get("date_info_duty","")).upper()
                if pick_day.endswith("26 Sep"): ok &= ("FRIDAY" in ds or "26" in ds)
                else: ok &= ("SATURDAY" in ds or "27" in ds)
            if ok: res.append(ev)
        st.write(f"Found {len(res)} event(s).")
        for ev in res:
            render_event_card(ev, scope="search", is_admin=is_admin, participant_name=current_user, admin_name=admin_name)
    else:
        pq = st.text_input("Search participant name").strip()
        s = load_store()
        hits = [p for p in s["participants"] if lnorm(pq) in p["name_key"]] if pq else []
        if hits and is_admin:
            st.markdown("**Matches**")
            for i, h in enumerate(sorted(hits, key=lambda r: (r["event"], r["name"]))):
                c1, c2, c3, c4 = st.columns([2,2,1,1])
                with c1: st.write(f"**{h['name']}**")
                with c2: st.caption(f"{h.get('subcat') or 'General'} • {h['event']}")
                with c3:
                    st.caption("Open event below")
                with c4:
                    if st.button("Remove", key=f"rm_hit_{i}"):
                        scdisp = h.get('subcat') or 'General'
                        if remove_participant_exact(h['event'], h['name'], scdisp):
                            st.warning(f"Removed {h['name']} from {h['event']} [{scdisp}]")
        ev_keys = {p["event_key"] for p in hits}
        res = [EVENTS_BY_KEY[k] for k in ev_keys if k in EVENTS_BY_KEY]
        st.write(f"Found {len(res)} event(s).")
        for ev in res:
            render_event_card(ev, scope="partsearch", is_admin=is_admin, participant_name=current_user, admin_name=admin_name)

# --- Timeline ---
with tab2:
    st.subheader("Event Timeline (chronological)")
    items = []
    for ev in EVENTS:
        sdt, edt = parse_datetime_fields(ev)
        items.append((sdt or datetime(2099,1,1), edt, ev))
    items.sort(key=lambda x: x[0])
    for sdt, edt, ev in items:
        with st.container(border=True):
            st.write(f"**{ev['name']}** — {ev.get('venue','')}")
            st.caption(ev.get("date") or ev.get("date_info_duty",""))
            c1, c2 = st.columns([1,4])
            with c1: st.code((ev.get("time") or "").strip() or "TBD")
            with c2:
                # rough progress bar (assumes 2h duration if end missing)
                if sdt:
                    total = ((edt or (sdt + timedelta(hours=2))) - sdt).total_seconds()
                    prog = (datetime.now() - sdt).total_seconds()
                    pct = int(max(0, min(100, (prog/total)*100))) if total>0 else 0
                else:
                    pct = 0
                st.progress(pct)
                st.caption(status_badge(sdt, edt))

# --- Your Events ---
with tab3:
    if not current_user:
        st.info("Login as Participant to view your events.")
    else:
        s = load_store()
        my_keys = [p["event_key"] for p in s["participants"] if p["name_key"] == nkey(current_user)]
        mine = [EVENTS_BY_KEY[k] for k in my_keys if k in EVENTS_BY_KEY]
        if not mine:
            st.info("You are not registered for any event yet.")
        for ev in mine:
            render_event_card(ev, scope="mine", is_admin=is_admin, participant_name=current_user, admin_name=admin_name)

# --- Live Messages ---
with tab4:
    st.subheader("Live Messages — WhatsApp style")
    st.caption("This view refreshes every ~3 seconds when 'Auto refresh' is ON.")
    auto = st.checkbox("Auto refresh", value=True)
    if auto:
        try:
            qp = st.query_params
            qp["_"] = str(int(time.time()//3))
        except Exception:
            pass

    s = load_store()
    if is_admin:
        ev_names = ["--"] + [ev["name"] for ev in EVENTS]
        pick_ev = st.selectbox("Select event", ev_names, index=0)
        if pick_ev != "--":
            plist = event_participants(pick_ev, "All")
            pick_p = st.selectbox("Select participant", ["--"] + [p["name"] for p in plist])
            if pick_p != "--":
                evk = ekey(pick_ev)
                pk = nkey(pick_p)
                thread = get_thread(evk, pk)
                st.markdown(f"#### {pick_ev} — {pick_p}")
                st.markdown('<div class="chat-wrap">', unsafe_allow_html=True)
                for m in thread:
                    me = (admin_name and nkey(admin_name) == m["from_key"])
                    who = "me" if me else "them"
                    st.markdown(f'<div class="msg {who}">{m["text"]}<small>{m["from"]} • {m["timestamp"]}</small></div>', unsafe_allow_html=True)
                st.markdown('</div>', unsafe_allow_html=True)
                txt = st.text_area("Type a message")
                if st.button("Send") and (txt or '').strip():
                    send_message(pick_p, admin_name or "Admin", pick_ev, (txt or '').strip(), to_role="participant")
                    st.success("Sent.")
    else:
        my_keys = [p["event_key"] for p in s["participants"] if p["name_key"] == nkey(current_user)]
        my_events = [EVENTS_BY_KEY[k]["name"] for k in my_keys if k in EVENTS_BY_KEY]
        pick_ev = st.selectbox("Select your event", ["--"] + my_events)
        if pick_ev != "--":
            evk = ekey(pick_ev)
            pk = nkey(current_user)
            thread = get_thread(evk, pk)
            st.markdown(f"#### {pick_ev} — Chat with Admins")
            st.markdown('<div class="chat-wrap">', unsafe_allow_html=True)
            for m in thread:
                me = (nkey(current_user) == m["from_key"])
                who = "me" if me else "them"
                st.markdown(f'<div class="msg {who}">{m["text"]}<small>{m["from"]} • {m["timestamp"]}</small></div>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
            txt = st.text_area("Type a message")
            if st.button("Send") and (txt or '').strip():
                send_message("Admins", current_user, pick_ev, (txt or '').strip(), to_role="admin")
                st.success("Sent.")

# --- Online ---
with tab5:
    st.subheader("Currently Online (recently active)")
    s = load_store()
    rows = sorted(s.get("sessions", []), key=lambda r: r.get("last_seen",""), reverse=True)[:50]
    st.write(pd.DataFrame(rows))

# --- Admin Data ---
def _split_std_div(grade: str):
    g = (grade or "").strip().replace(".", "")
    m = re.match(r"^(\d{1,2})\s*([A-Za-z])$", g)
    if m: return m.group(1), m.group(2).upper()
    m = re.match(r"^(\d{1,2})\s*-\s*([A-Za-z])$", g)
    if m: return m.group(1), m.group(2).upper()
    m = re.match(r"^(\d{1,2})$", g)
    if m: return m.group(1), ""
    return "", ""

def _dates_for_export(ev: dict):
    duty = (ev.get("date_info_duty") or ev.get("date") or "").strip()
    u = duty.upper()
    if "BOTH" in u or "26TH & 27TH" in u or "26 AND 27" in u:
        return "both 26 and 27"
    m = re.search(r"(26|27)[/\-](09)[/\-](2025)", duty)
    if m:
        return f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
    if "FRIDAY" in u: return "26/09/2025"
    if "SATURDAY" in u: return "27/09/2025"
    return duty or ""

with tab6:
    st.subheader("Admin — Consolidated Data Export")
    if not is_admin:
        st.info("Login as Admin to export or edit categories.")
    else:
        s = load_store()
        rows = []
        for p in s["participants"]:
            ev = EVENTS_BY_KEY.get(p["event_key"])
            if not ev: continue
            std, div = _split_std_div(p.get("grade",""))
            rows.append({
                "NAME OF THE EVENT": ev.get("name",""),
                "TEACHER IN CHARGE": ev.get("teacher_in_charge",""),
                "NAME OF PARTICIPANTS": p.get("name",""),
                "EMAIL ID OF PARTICIPANTS": p.get("email",""),
                "PHONE NUMBER": p.get("phone",""),
                "STD": std,
                "DIV": div,
                "DATES": _dates_for_export(ev),
                "CATEGORY": (p.get("subcat") or ev.get("age_category",""))
            })
        df = pd.DataFrame(rows, columns=[
            "NAME OF THE EVENT","TEACHER IN CHARGE","NAME OF PARTICIPANTS",
            "EMAIL ID OF PARTICIPANTS","PHONE NUMBER","STD","DIV","DATES","CATEGORY"
        ])
        st.dataframe(df, use_container_width=True)
        csv_bytes = df.to_csv(index=False).encode("utf-8")
        st.download_button("⬇️ Download Consolidated CSV", data=csv_bytes,
                           file_name="Cynosure_Participants_Consolidated.csv", mime="text/csv")

        st.divider()
        st.caption("ℹ️ CSV columns exactly mirror the brochure PDF headings.")
