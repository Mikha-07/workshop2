import os
from flask import Flask, redirect, url_for
from dotenv import load_dotenv

load_dotenv()
app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]

import login, MODULE2  # noqa: E402

app.register_blueprint(login.bp)
app.register_blueprint(MODULE2.bp)


@app.route("/")
def home():
    return redirect(url_for("login.login"))


if __name__ == "__main__":
    app.run(debug=True)