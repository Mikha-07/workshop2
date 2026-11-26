import os
import threading
import time

from flask import Flask, redirect, url_for
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get(
    "SECRET_KEY",
    "li-match-ai-development-key-2026"
)
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # uploads up to 3 MB

import login, MODULE2, MODULE4, admin, committee, profiles, chat, analytics

app.register_blueprint(login.bp)
app.register_blueprint(MODULE2.bp)
app.register_blueprint(MODULE4.bp)
app.register_blueprint(admin.bp)
app.register_blueprint(committee.bp)
app.register_blueprint(profiles.bp)
app.register_blueprint(chat.bp)
app.register_blueprint(analytics.bp)


@app.errorhandler(413)
def too_large(e):
    return "File too large (maximum 3 MB). Go back and choose a smaller image.", 413


@app.route("/")
def home():
    return redirect(url_for("login.login"))


def keep_database_awake():
    """Ping an idle database every few minutes.

    Neon suspends its compute after about five idle minutes, and waking it
    again costs several seconds, which the next page load then pays for.
    The ping keeps the pooled connections and the compute warm.
    """
    from db import warm

    warm()

    while True:
        time.sleep(240)
        warm()


if __name__ == "__main__":
    # With the debug reloader Werkzeug serves from a child process; only that
    # one should ping, or every reload would leave another pinger behind.
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        threading.Thread(
            target=keep_database_awake, name="db-keep-alive", daemon=True
        ).start()

    app.run(debug=True)
