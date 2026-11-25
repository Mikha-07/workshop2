"""One-to-one messages between the people who work together.

Who may write to whom:

    administrator  - other administrators only
    committee      - other committee members, the students assigned to them,
                     and employers
    employer       - committee members, and students who applied to one of
                     their vacancies
    student        - their committee member, and employers they applied to

A conversation is always just two people. Membership is checked on every page
and poll, so a link cannot be used to read somebody else's messages.

The database is in another region, so every statement costs about a third of a
second. Each page here therefore fetches what it needs in as few statements as
possible instead of looping over conversations.
"""

from datetime import datetime

from flask import Blueprint, abort, g, jsonify, redirect, request, url_for

from db import connection, query
from profiles import PERSON_SQL, ROLE_LABELS, page, person, signed_in

bp = Blueprint("chat", __name__, url_prefix="/messages")

MAX_MESSAGE = 2000

# The sender's name, for the message bubbles.
MESSAGE_SQL = """
    SELECT m.message_id, m.sender_id, m.body, m.sent_at,
           COALESCE(a.full_name, c.full_name, s.full_name, co.contact_person,
                    split_part(u.email, '@', 1)) AS sender_name
    FROM message m
    JOIN users u ON u.user_id = m.sender_id
    LEFT JOIN admin a ON a.user_id = u.user_id
    LEFT JOIN committee c ON c.user_id = u.user_id
    LEFT JOIN student s ON s.user_id = u.user_id
    LEFT JOIN company co ON co.user_id = u.user_id
    WHERE m.conversation_id = %s
"""

# Show somebody the mail only when they belong to it; the read mark rides along
# in the same statement so opening a thread is two round trips, not four.
SEND_SQL = """
    WITH mine AS (
        SELECT 1 FROM conversation_member
        WHERE conversation_id = %s AND user_id = %s
    ), added AS (
        INSERT INTO message (conversation_id, sender_id, body)
        SELECT %s, %s, %s FROM mine
        RETURNING message_id
    ), bumped AS (
        UPDATE conversation SET last_message_at = now()
        WHERE conversation_id = %s AND EXISTS (SELECT 1 FROM added)
        RETURNING 1
    )
    UPDATE conversation_member SET last_read_at = now()
    WHERE conversation_id = %s AND user_id = %s
      AND EXISTS (SELECT 1 FROM added)
"""


def short_when(stamp):
    """'now', '4m', '3h', '2d' or a date, for the friend list."""
    if not stamp:
        return ""

    now = datetime.now(stamp.tzinfo) if stamp.tzinfo else datetime.now()
    seconds = (now - stamp).total_seconds()

    if seconds < 60:
        return "now"
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 24 * 3600:
        return "%dh" % (seconds // 3600)
    if seconds < 7 * 24 * 3600:
        return "%dd" % (seconds // (24 * 3600))
    return stamp.strftime("%d %b")


# ---------- who may talk to whom ----------
def can_message(sender, other):
    """True when these two people are allowed to have a conversation."""
    if not sender or not other:
        return False

    if sender["user_id"] == other["user_id"]:
        return False

    pair = tuple(sorted((sender["role"], other["role"])))

    if pair == ("admin", "admin"):
        return True

    if pair in (("committee", "committee"), ("committee", "employer")):
        return True

    if pair == ("committee", "student"):
        committee = sender if sender["role"] == "committee" else other
        student = other if sender["role"] == "committee" else sender

        return (student["student_committee_id"] is not None
                and student["student_committee_id"] == committee["committee_id"])

    if pair == ("employer", "student"):
        employer = sender if sender["role"] == "employer" else other
        student = other if sender["role"] == "employer" else sender

        return query(
            """
            SELECT 1
            FROM application a
            JOIN vacancy v ON v.vacancy_id = a.vacancy_id
            WHERE a.student_id=%s AND v.company_id=%s
            LIMIT 1
            """,
            (student["student_id"], employer["company_id"]),
            one=True,
        ) is not None

    return False


def contacts(me):
    """The people this account is allowed to start a conversation with."""
    role = me["role"]

    if role == "admin":
        where = "u.role = 'admin'"
        params = ()

    elif role == "committee":
        where = ("u.role = 'committee'"
                 " OR (u.role = 'employer' AND co.verification_status = 'approved')"
                 " OR (u.role = 'student' AND s.committee_id = %s)")
        params = (me["committee_id"],)

    elif role == "employer":
        where = ("u.role = 'committee'"
                 " OR (u.role = 'student' AND EXISTS ("
                 "SELECT 1 FROM application a"
                 " JOIN vacancy v ON v.vacancy_id = a.vacancy_id"
                 " WHERE a.student_id = s.student_id AND v.company_id = %s))")
        params = (me["company_id"],)

    else:
        where = ("(u.role = 'committee' AND c.committee_id = %s)"
                 " OR (u.role = 'employer' AND EXISTS ("
                 "SELECT 1 FROM application a"
                 " JOIN vacancy v ON v.vacancy_id = a.vacancy_id"
                 " WHERE a.student_id = %s AND v.company_id = co.company_id))")
        params = (me["student_committee_id"], me["student_id"])

    return query(
        PERSON_SQL
        + " WHERE u.user_id <> %s AND u.account_status = 'active' AND ("
        + where
        + ") ORDER BY u.role, full_name",
        (me["user_id"],) + params,
    )


def grouped_contacts(rows):
    """Contacts split into one group per role, in a stable order."""
    groups = []

    for role in ("committee", "employer", "student", "admin"):
        people = [row for row in rows if row["role"] == role]
        if people:
            groups.append((ROLE_LABELS.get(role, role), people))

    return groups


# ---------- conversations ----------
def member_ids(conversation_id):
    return [
        row["user_id"]
        for row in query(
            "SELECT user_id FROM conversation_member WHERE conversation_id=%s",
            (conversation_id,),
        )
    ]


def thread_person(conversation_id, me_id):
    """The other person, but only when this account is really in the thread."""
    return query(
        PERSON_SQL
        + " WHERE u.user_id IN (SELECT user_id FROM conversation_member"
        " WHERE conversation_id=%s AND user_id<>%s)"
        " AND EXISTS (SELECT 1 FROM conversation_member mine"
        " WHERE mine.conversation_id=%s AND mine.user_id=%s)"
        " ORDER BY u.user_id LIMIT 1",
        (conversation_id, me_id, conversation_id, me_id),
        one=True,
    )


def direct_conversation(a_id, b_id):
    """The conversation these two already share, if there is one."""
    row = query(
        """
        SELECT c.conversation_id
        FROM conversation c
        JOIN conversation_member first
          ON first.conversation_id = c.conversation_id AND first.user_id = %s
        JOIN conversation_member second
          ON second.conversation_id = c.conversation_id AND second.user_id = %s
        WHERE (SELECT count(*) FROM conversation_member everyone
               WHERE everyone.conversation_id = c.conversation_id) = 2
        LIMIT 1
        """,
        (a_id, b_id),
        one=True,
    )
    return row["conversation_id"] if row else None


def conversations(me):
    """Every conversation this person is in, newest activity first.

    One query for the whole list: the other person, their photo, the last
    message and the unread count all come back with the conversation.
    """
    rows = query(
        """
        SELECT c.conversation_id,
               c.last_message_at AS last_at,
               other.user_id   AS other_id,
               other.role      AS other_role,
               other.email     AS other_email,
               other.full_name AS other_name,
               other.subtitle  AS other_subtitle,
               other.has_photo AS other_has_photo,
               last.body       AS last_body,
               last.sender_id  AS last_sender_id,
               (SELECT count(*) FROM message m
                 WHERE m.conversation_id = c.conversation_id
                   AND m.sender_id <> %s
                   AND (mine.last_read_at IS NULL OR m.sent_at > mine.last_read_at)
               ) AS unread
        FROM conversation c
        JOIN conversation_member mine
          ON mine.conversation_id = c.conversation_id AND mine.user_id = %s
        LEFT JOIN LATERAL (
            SELECT u.user_id, u.email, u.role,
                   COALESCE(a.full_name, cm.full_name, s.full_name,
                            co.contact_person, split_part(u.email, '@', 1)) AS full_name,
                   CASE u.role
                       WHEN 'student'   THEN s.programme
                       WHEN 'committee' THEN cm.department
                       WHEN 'employer'  THEN co.company_name
                   END AS subtitle,
                   (p.avatar_data IS NOT NULL) AS has_photo
            FROM conversation_member om
            JOIN users u ON u.user_id = om.user_id
            LEFT JOIN admin a ON a.user_id = u.user_id
            LEFT JOIN committee cm ON cm.user_id = u.user_id
            LEFT JOIN student s ON s.user_id = u.user_id
            LEFT JOIN company co ON co.user_id = u.user_id
            LEFT JOIN user_profile p ON p.user_id = u.user_id
            WHERE om.conversation_id = c.conversation_id AND om.user_id <> %s
            ORDER BY om.user_id
            LIMIT 1
        ) other ON TRUE
        LEFT JOIN LATERAL (
            SELECT m.body, m.sender_id FROM message m
            WHERE m.conversation_id = c.conversation_id
            ORDER BY m.message_id DESC
            LIMIT 1
        ) last ON TRUE
        ORDER BY c.last_message_at DESC
        """,
        (me["user_id"], me["user_id"], me["user_id"]),
    )

    result = []

    for row in rows:
        others = []

        if row["other_id"]:
            others.append({
                "user_id": row["other_id"],
                "role": row["other_role"],
                "email": row["other_email"],
                "full_name": row["other_name"],
                "subtitle": row["other_subtitle"],
                "has_photo": row["other_has_photo"],
            })

        result.append({
            "conversation_id": row["conversation_id"],
            "others": others,
            "last": ({"body": row["last_body"], "sender_id": row["last_sender_id"]}
                     if row["last_body"] is not None else None),
            "unread": row["unread"],
            "when": short_when(row["last_at"]) if row["last_at"] else "",
        })

    return result


def thread_messages(conversation_id, after=None, reader=None):
    """Messages in order. With `reader`, also mark the conversation read."""
    sql = MESSAGE_SQL
    params = [conversation_id]

    if after:
        sql += " AND m.message_id > %s"
        params.append(after)

    sql += " ORDER BY m.message_id"

    if not reader:
        return query(sql, tuple(params))

    sql = ("WITH marked AS (UPDATE conversation_member SET last_read_at=now()"
           " WHERE conversation_id=%s AND user_id=%s RETURNING 1) " + sql)
    return query(sql, (conversation_id, reader) + tuple(params))


def mark_read(conversation_id, user_id):
    query(
        "UPDATE conversation_member SET last_read_at=now() "
        "WHERE conversation_id=%s AND user_id=%s",
        (conversation_id, user_id),
    )


# ---------- pages ----------
@bp.route("/")
@signed_in
def index():
    me = g.me
    rows = conversations(me)

    return page(
        "chat/list.html",
        me,
        conversations=rows,
        unread_total=sum(row["unread"] for row in rows),
        groups=grouped_contacts(contacts(me)),
    )


@bp.route("/start", methods=["POST"])
@signed_in
def start():
    """Open the conversation with somebody picked from the contact list."""
    me = g.me
    other = person(request.form.get("user_id", type=int))

    if not other or not can_message(me, other):
        abort(403)

    existing = direct_conversation(me["user_id"], other["user_id"])

    if existing:
        return redirect(url_for("chat.thread", conversation_id=existing))

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO conversation (created_by) VALUES (%s) RETURNING conversation_id",
            (me["user_id"],),
        )
        conversation_id = cur.fetchone()["conversation_id"]

        cur.executemany(
            "INSERT INTO conversation_member (conversation_id, user_id, last_read_at) "
            "VALUES (%s, %s, now())",
            [(conversation_id, me["user_id"]), (conversation_id, other["user_id"])],
        )

    return redirect(url_for("chat.thread", conversation_id=conversation_id))


@bp.route("/<int:conversation_id>")
@signed_in
def thread(conversation_id):
    me = g.me
    other = thread_person(conversation_id, me["user_id"])

    if not other:
        abort(403)

    messages = thread_messages(conversation_id, reader=me["user_id"])

    return page(
        "chat/thread.html",
        me,
        conversation_id=conversation_id,
        others=[other],
        messages=messages,
        last_id=messages[-1]["message_id"] if messages else 0,
    )


@bp.route("/<int:conversation_id>/send", methods=["POST"])
@signed_in
def send(conversation_id):
    me = g.me
    body = (request.form.get("body") or "").strip()[:MAX_MESSAGE]

    if body:
        query(
            SEND_SQL,
            (conversation_id, me["user_id"],
             conversation_id, me["user_id"], body,
             conversation_id,
             conversation_id, me["user_id"]),
        )

    return redirect(url_for("chat.thread", conversation_id=conversation_id) + "#latest")


@bp.route("/<int:conversation_id>/poll")
@signed_in
def poll(conversation_id):
    """New messages since `after`, for the page to append without a reload."""
    me = g.me

    if me["user_id"] not in member_ids(conversation_id):
        abort(403)

    after = request.args.get("after", type=int) or 0
    messages = thread_messages(conversation_id, after)

    if messages:          # do not write on every quiet poll
        mark_read(conversation_id, me["user_id"])

    return jsonify([
        {
            "id": message["message_id"],
            "mine": message["sender_id"] == me["user_id"],
            "name": message["sender_name"],
            "body": message["body"],
            "time": message["sent_at"].strftime("%d %b, %I:%M %p") if message["sent_at"] else "",
        }
        for message in messages
    ])
