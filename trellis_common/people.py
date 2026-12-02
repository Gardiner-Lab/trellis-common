"""
Who is signed in, and whose work they may see — the suite's one copy.

Every module in Trellis Tools asks the same questions: who is signed in, which labs are
they in, do they lead one, are they a lab admin, who shares a chair group with them, who
has left, and what name do they go by. The answers come from the suite's proxy (an
X-Suite-User header on every request, stripped from what the browser sends), the account
directory and suite.db. All of it is read, never written.

This was five copies that had drifted: 314 lines in the notebook, 189 in stocks, 173 each
in the map and booking. The notebook's was the fullest and is taken as canonical here,
with what only the others had folded in:

    public_url()       from stocks — where people reach the suite, for QR codes on labels
    chair_groups()     from the map — every chair group and the labs in it
    everyone()         from the map — accounts to tag, the demo's seeing only the demo's
    in_demo(username)  from the map — as a function as well as a Person property
    labs()             from the map — now carries chair_group_id too, and guards a suite
                       from before chair groups with _has_column

One conflict could not be folded in silently, and is renamed rather than guessed at:

    memberships()               (notebook) every person's labs: username -> {...}
    membership_labs(username)   (map, booking) ONE person's labs, in join order

Both names existed as `memberships` with different signatures and different return types.
A module moving to this package changes its call sites to whichever it meant; nothing here
guesses which.

Only run behind the suite's proxy: reachable directly, anyone could set the header.
"""

import os
import sqlite3
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from flask import g, request

HEADER = 'X-Suite-User'


@dataclass
class Person:
    username: str
    is_admin: bool = False
    lab: Optional[str] = None
    lab_role: str = 'member'          # 'lab_lead' or 'member'
    lab_id: Optional[str] = None      # the suite's id for the lab, as text: what shares name
    # All their labs, first joined first: {'lab', 'lab_id', 'role'}; lab, lab_role and lab_id are the first's.
    labs: List[dict] = field(default_factory=list)

    @property
    def lab_ids(self) -> set:
        return {m['lab_id'] for m in self.labs if m.get('lab_id')} or ({self.lab_id} if self.lab_id else set())

    @property
    def in_demo(self) -> bool:
        """In the suite's teaching demo: every lab of theirs is one of the demo's (demo_lab_ids)."""
        cached = self.__dict__.get('_in_demo')
        if cached is None:
            mine = self.lab_ids
            cached = not self.is_admin and bool(mine) and mine <= demo_lab_ids()
            self.__dict__['_in_demo'] = cached
        return cached

    @property
    def admin_lab_ids(self) -> set:
        """
        The labs they run: a lab admin their own, an administrator every lab. The map and
        booking need this to decide who may draw a floor plan or add a room; it is the same
        question as `administered()`, by lab id rather than by name.
        """
        if self.is_admin:
            return {lab['id'] for lab in labs()}
        return {m['lab_id'] for m in self.labs if m.get('lab_admin') and m.get('lab_id')}

    @property
    def led_lab_ids(self) -> set:
        return {m['lab_id'] for m in self.labs if m.get('lab_id') and m['role'] == 'lab_lead'}

    @property
    def role(self) -> str:
        if self.is_admin:
            return 'admin'
        return 'lab_lead' if self.lab_role == 'lab_lead' or any(m['role'] == 'lab_lead' for m in self.labs) \
            else 'member'

    @property
    def is_lab_lead(self) -> bool:
        """Leads at least one of their labs."""
        return self.role == 'lab_lead'

    def lab_names(self, led_only: bool = False) -> set:
        """Their labs (casefolded names); led_only, the ones they lead."""
        labs = self.labs or ([{'lab': self.lab, 'role': self.lab_role}] if self.lab else [])
        return {m['lab'].casefold() for m in labs if m.get('lab') and (not led_only or m['role'] == 'lab_lead')}

    def leads(self, lab: Optional[str]) -> bool:
        return bool(lab) and lab.casefold() in self.lab_names(led_only=True)

    def shares_lab(self, username: Optional[str]) -> bool:
        """In a lab together with this person."""
        if not username:
            return False
        if username == self.username:
            return True
        return bool(self.lab_names() & _names(membership(username)))

    def oversees(self, username: Optional[str]) -> bool:
        """
        May open this person's notebook (beyond what is shared): who sees whose.

        - Themselves, and an administrator of the suite: always.
        - A lab admin: everyone in a lab they are lab admin of, lab leads too, but not another lab
          admin: lab admins read each other's notebooks only where something is shared.
        - A lab lead: everyone in a lab they lead except a lab admin. A notebook is one thing, not
          one per lab, so someone who is lab admin of any lab stays closed to lab leads and to the
          other lab admins.
        - A member: only their own.

        A lab admin who has left (archived) is open again to the leads and lab admins of the labs
        they were lab admin of, not of labs they were only a member or lab lead of, so their work
        stays reachable by their own lab rather than only by a restore from backup.
        """
        if not username:
            return False
        if username == self.username or self.is_admin:
            return True
        member = membership(username)
        if not member:
            return False
        theirs = {}
        for m in member.get('labs', []):
            if m.get('lab'):
                key = m['lab'].casefold()
                theirs[key] = max(theirs.get(key, 0), rank(m))
        their_rank = max(theirs.values(), default=0)
        gone = username in archived()
        mine = self.labs or ([{'lab': self.lab, 'role': self.lab_role}] if self.lab else [])
        for lab in mine:
            if not lab.get('lab') or lab['lab'].casefold() not in theirs or rank(lab) < 1:
                continue
            # Lab leads and lab admins alike: not someone who is lab admin of any lab ...
            if their_rank < 2:
                return True
            # ... unless they have left, and only in a lab they were lab admin of.
            if gone and theirs[lab['lab'].casefold()] == 2:
                return True
        return False

    def to_dict(self) -> dict:
        return {'username': self.username, 'role': self.role, 'lab': self.lab, 'lab_id': self.lab_id,
                'labs': [{'lab': m['lab'], 'lab_id': m['lab_id'], 'role': m['role']} for m in self.labs],
                'is_admin': self.is_admin}


def _read(path: str, sql: str, args=()) -> List[sqlite3.Row]:
    if not path or not os.path.exists(path):
        return []
    try:
        conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []


def directory_path() -> str:
    return os.environ.get('MOCLO_DATABASE_PATH', '/moclo/moclo.db')


def suite_path() -> str:
    return os.environ.get('SUITE_DATABASE_PATH', '/suite/suite.db')


def account(username: str) -> Optional[dict]:
    """The person's entry in the suite's account directory."""
    rows = _read(directory_path(), 'SELECT * FROM users WHERE username = ?', (username,))
    if not rows:
        return None
    row = dict(rows[0])
    row['is_admin'] = bool(row.get('is_admin'))
    return row


def memberships() -> Dict[str, dict]:
    """
    username -> {'lab', 'lab_id', 'role'} of their first lab, and 'labs': all
    of them, first joined first, each with their role there ('lab_lead' or
    'member') and 'admin': whether they are that lab's lab admin (a lab lead
    with lab_admin set in the suite). From the suite: lab_members, or the
    members table of a suite from before people could be in several labs.
    """
    rows = _read(suite_path(), 'SELECT m.username, labs.name AS lab, labs.id AS lab_id, m.role, m.lab_admin '
                               'FROM lab_members m JOIN labs ON labs.id = m.lab_id ORDER BY m.joined_at, m.rowid')
    if not rows:
        # A suite from before lab admins were told apart from lab leads.
        rows = _read(suite_path(), 'SELECT m.username, labs.name AS lab, labs.id AS lab_id, m.role, 0 AS lab_admin '
                                   'FROM lab_members m JOIN labs ON labs.id = m.lab_id ORDER BY m.joined_at, m.rowid')
    if not rows:
        rows = _read(suite_path(), 'SELECT members.username, labs.name AS lab, labs.id AS lab_id, members.role, '
                                   '0 AS lab_admin FROM members JOIN labs ON labs.id = members.lab_id')
    found: Dict[str, dict] = {}
    for r in rows:
        role = r['role'] or 'member'
        lab = {'lab': r['lab'], 'lab_id': str(r['lab_id']) if r['lab_id'] is not None else None,
               'role': role, 'admin': role == 'lab_lead' and bool(r['lab_admin'])}
        found.setdefault(r['username'], {**lab, 'labs': []})['labs'].append(lab)
    return found


def rank(lab: dict) -> int:
    """Standing in one lab: 2 its lab admin, 1 a lab lead, 0 a member (the suite's RANK)."""
    if lab.get('admin'):
        return 2
    return 1 if lab.get('role') == 'lab_lead' else 0


def _names(member: Optional[dict]) -> set:
    return {m['lab'].casefold() for m in (member or {}).get('labs', []) if m.get('lab')}


def membership(username: str) -> Optional[dict]:
    return memberships().get(username)


def _has_column(table: str, column: str) -> bool:
    return column in {r['name'] for r in _read(suite_path(), f'PRAGMA table_info({table})')}


def labs() -> List[dict]:
    """
    The suite's labs: [{'id', 'name', 'chair_group_id'}], by name. chair_group_id is None
    for a lab in no chair group, and for every lab in a suite from before chair groups.
    """
    group = 'chair_group_id' if _has_column('labs', 'chair_group_id') else 'NULL AS chair_group_id'
    return [{'id': str(r['id']), 'name': r['name'],
             'chair_group_id': str(r['chair_group_id']) if r['chair_group_id'] is not None else None}
            for r in _read(suite_path(), f'SELECT id, name, {group} FROM labs ORDER BY name COLLATE NOCASE')]


def chair_groups() -> List[dict]:
    """Every chair group: {'id', 'name', 'labs': [lab ids]}."""
    in_group: Dict[str, List[str]] = {}
    for lab in labs():
        if lab['chair_group_id']:
            in_group.setdefault(lab['chair_group_id'], []).append(lab['id'])
    return [{'id': str(r['id']), 'name': r['name'], 'labs': in_group.get(str(r['id']), [])}
            for r in _read(suite_path(), 'SELECT id, name FROM chair_groups ORDER BY name COLLATE NOCASE')]


def membership_labs(username: Optional[str]) -> List[dict]:
    """
    ONE person's labs, first joined first: {'lab_id', 'lab', 'role', 'lab_admin'}.

    The map and booking called this `memberships`; the notebook's `memberships()` means
    something else (everyone's). Renamed so the two cannot be confused.
    """
    admin = 'm.lab_admin' if _has_column('lab_members', 'lab_admin') else '0 AS lab_admin'
    rows = _read(suite_path(), f'SELECT labs.id AS lab_id, labs.name AS lab, m.role, {admin} '
                               'FROM lab_members m JOIN labs ON labs.id = m.lab_id '
                               'WHERE m.username = ? ORDER BY m.joined_at, m.rowid', (username or '',))
    return [{'lab_id': str(r['lab_id']), 'lab': r['lab'], 'role': r['role'] or 'member',
             # A lab admin is a lab lead who also runs the lab's people.
             'lab_admin': bool(r['lab_admin']) and (r['role'] == 'lab_lead')} for r in rows]


def in_demo(username: Optional[str]) -> bool:
    """
    In the teaching demo: every lab of theirs is one of the demo's. Person.in_demo asks the
    same of a signed-in person; this asks it of a username.
    """
    demo = demo_lab_ids()
    mine = {m['lab_id'] for m in membership_labs(username)} if demo and username else set()
    return bool(mine) and mine <= demo


def public_url() -> str:
    """
    Where people reach the suite, for the QR codes on labels: as an administrator set it on
    the dashboard's Hosting tab, else SUITE_PUBLIC_URL; '' for neither.
    """
    rows = _read(suite_path(), "SELECT value FROM settings WHERE key = 'hosting.public_url'")
    value = rows[0]['value'] if rows else os.environ.get('SUITE_PUBLIC_URL', '')
    return (value or '').rstrip('/')


def everyone(include_archived: bool = False, seen_by: Optional[str] = None) -> List[str]:
    """
    Everyone with an account, by name: not those who left, unless asked for. Seen by someone
    in the demo, only the demo's people.
    """
    gone = {} if include_archived else archived()
    only = demo_people() if seen_by and in_demo(seen_by) else None
    return [r['username'] for r in _read(directory_path(),
                                         'SELECT username FROM users ORDER BY username COLLATE NOCASE')
            if r['username'] != 'system' and r['username'] not in gone
            and (only is None or r['username'] in only)]


def chair_group_labs(lab_ids) -> set:
    """
    These labs and the labs they work with: every lab in a chair group with any
    of them (the suite's labs.chair_group_id). A lab in no chair group works
    with itself alone, as does every lab in a suite from before chair groups.
    """
    lab_ids = {str(i) for i in lab_ids if i}
    rows = _read(suite_path(), 'SELECT id, chair_group_id FROM labs')
    groups = {str(r['chair_group_id']) for r in rows if str(r['id']) in lab_ids and r['chair_group_id']}
    return lab_ids | {str(r['id']) for r in rows if r['chair_group_id'] and str(r['chair_group_id']) in groups}


def archived() -> Dict[str, str]:
    """
    People who have left: archived by their lab admin or an administrator on the
    suite's dashboard (suite.db: archived), username -> when (UTC). Their work
    stays for their labs; they are left out of lists of people to choose from.
    """
    return {r['username']: r['archived_at'] for r in _read(suite_path(), 'SELECT username, archived_at FROM archived')}


def display_names() -> Dict[str, str]:
    """
    username -> the name they go by, set on the suite's dashboard (suite.db: display_names).
    Only people who have one; a suite from before display names has none.
    """
    return {r['username']: r['name'] for r in _read(suite_path(), 'SELECT username, name FROM display_names')
            if r['name']}


def shown(username: Optional[str], names: Optional[Dict[str, str]] = None) -> Optional[str]:
    """How a person is shown: their display name, or their username without one."""
    if not username:
        return username
    return (display_names() if names is None else names).get(username) or username


def colleagues(username: str) -> List[str]:
    """Everyone in a lab of this person's chair group(s) (their own labs included), but them and those who left, by name."""
    member = membership(username) or {}
    labs = chair_group_labs(m['lab_id'] for m in member.get('labs', []))
    gone = archived()
    return sorted(u for u, m in memberships().items()
                  if u != username and u not in gone and labs & {x['lab_id'] for x in m.get('labs', []) if x.get('lab_id')})


def demo_lab_ids() -> set:
    """
    The teaching demo's labs: those in the chair group the suite records as the demo's (suite.db
    settings 'demo.chair_group', set by the suite's demo/accounts.py). Its people see the demo's
    notebooks and protocols only: not every lab's protocols, nor what a real lab shares with them.
    """
    rows = _read(suite_path(), "SELECT value FROM settings WHERE key = 'demo.chair_group'")
    group = rows[0]['value'] if rows else None
    if not group:
        return set()
    return {str(r['id']) for r in _read(suite_path(), 'SELECT id FROM labs WHERE chair_group_id = ?', (group,))}


def demo_people() -> set:
    demo = demo_lab_ids()
    return {u for u, m in memberships().items()
            if demo and any(x.get('lab_id') in demo for x in m.get('labs', []))} if demo else set()


def people_for(person: 'Person') -> List[str]:
    """people(), but only the demo's for someone in the demo."""
    found = people()
    if person is not None and person.in_demo:
        demo = demo_people()
        found = [u for u in found if u in demo]
    return found


def labs_for(person: 'Person') -> List[dict]:
    """labs(), but only the demo's for someone in the demo."""
    found = labs()
    if person is not None and person.in_demo:
        demo = demo_lab_ids()
        found = [lab for lab in found if lab['id'] in demo]
    return found


def lab_name(lab_id: Optional[str]) -> Optional[str]:
    return next((lab['name'] for lab in labs() if lab['id'] == lab_id), None) if lab_id else None


def people() -> List[str]:
    """Everyone with an account who has not left, by name."""
    gone = archived()
    return [r['username'] for r in _read(directory_path(), 'SELECT username FROM users ORDER BY username')
            if r['username'] not in gone]


def current() -> Optional[Person]:
    """Whoever the suite says is signed in, for this request."""
    if 'person' in g:
        return g.person
    username = request.headers.get(HEADER, '').strip()
    person = None
    if username:
        entry = account(username)
        member = membership(username) or {}
        person = Person(username=username, is_admin=bool(entry and entry['is_admin']),
                        lab=member.get('lab'), lab_role=member.get('role') or 'member',
                        lab_id=member.get('lab_id'), labs=member.get('labs') or [])
    g.person = person
    return person
