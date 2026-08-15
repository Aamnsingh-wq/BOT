from __future__ import annotations

from flask import Blueprint, redirect, request, session, url_for

oauth_bp = Blueprint("oauth", __name__)


@oauth_bp.route("/login")
def login():
    return redirect(url_for("index"))


@oauth_bp.route("/callback")
def callback():
    session["oauth"] = True
    return redirect(url_for("index"))
