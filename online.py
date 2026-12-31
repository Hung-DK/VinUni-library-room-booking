"""Start the app online. The Dockerfile runs this file. On your own computer, use run.py."""

import os
import time

import mysql.connector

from app import create_app


def create_app_when_mysql_is_ready():
    """With new sample data, MySQL needs about a minute to start. The app must not give up."""
    for _ in range(60):
        try:
            return create_app()
        except mysql.connector.Error as error:
            print("Waiting for MySQL:", error, flush=True)
            time.sleep(3)
    return create_app()


def add_online_headers(response):
    # This is a student project, so search engines must not list it
    response.headers["X-Robots-Tag"] = "noindex"
    # For a year, the browser opens this site only with https, also if somebody types http
    response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


def create_online_app():
    app = create_app_when_mysql_is_ready()
    app.config["SESSION_COOKIE_SECURE"] = True      # send the login cookie only over https
    app.after_request(add_online_headers)
    return app


if __name__ == "__main__":
    # Flask's own server is only for development. waitress is installed by the Dockerfile.
    from waitress import serve

    # The host receives the https request and passes it on to us as http. The X-Forwarded
    # headers say what the visitor asked for. Links in the QR codes need this.
    serve(create_online_app(), host="0.0.0.0", port=int(os.environ["PORT"]), threads=8,
          trusted_proxy="*", trusted_proxy_headers="x-forwarded-host x-forwarded-proto")
