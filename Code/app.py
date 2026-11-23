import os
from flask import Flask, redirect, url_for
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ.get(
    "SECRET_KEY",
    "li-match-ai-development-key-2026"
)
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # uploads up to 3 MB

import login, MODULE2, MODULE4, admin, committee

app.register_blueprint(login.bp)
app.register_blueprint(MODULE2.bp)
app.register_blueprint(MODULE4.bp)
app.register_blueprint(admin.bp)
app.register_blueprint(committee.bp)


@app.errorhandler(413)
def too_large(e):
    return "File too large (maximum 3 MB). Go back and choose a smaller image.", 413


@app.route("/")
def home():
    return redirect(url_for("login.login"))


if __name__ == "__main__":
    app.run(debug=True)