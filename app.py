import logging
import os

from flask import Flask, request

from config import Config
from logsetup import LEVELS, configure_logging, current_level, default_level, set_level
from routes.nowplaying import nowplaying_bp
from routes.custom import custom_bp

log = logging.getLogger(__name__)

MIGRATION_GUIDE = "https://github.com/werdeil/lyrion-dashboard/blob/master/plugin/README.md#moving-from-docker"


def _log_startup(flask_app):
    """Report the effective configuration once, as the container resolved it."""
    log.info(
        "lyrion-dashboard %s starting (lyrion=%s, providers=%s, dev=%s, log_level=%s)",
        flask_app.config["VERSION"],
        flask_app.config["LYRION_HOST"] or "UNSET",
        os.getenv("LYRICS_PROVIDERS", "lrclib,musixmatch,netease,genius"),
        flask_app.config["DEV"],
        logging.getLevelName(logging.getLogger().level),
    )
    log.warning("this version is deprecated: it gets fixes but no new features. Lyrion Dashboard is now a Lyrion plugin, see %s",
                MIGRATION_GUIDE)
    if not flask_app.config["LYRION_HOST"]:
        log.error("LYRION_HOST is not set: no player, cover or now-playing data will load")
    for label, path in (
        ("library.db", flask_app.config["DB_PATH"]),
        ("persist.db", flask_app.config["DB_PERSIST_PATH"]),
    ):
        if not os.path.isfile(path):
            log.error("%s not found at %s: check LYRION_DATA_DIR (or DB_DIR/DB_PERSIST_DIR) and the volume mounts",
                      label, path)
        elif not os.access(path, os.R_OK):
            log.error("%s at %s is not readable by the container user", label, path)
        else:
            log.info("%s found at %s", label, path)


def create_app():
    flask_app = Flask(__name__)
    flask_app.config.from_object(Config)

    if configure_logging():
        _log_startup(flask_app)

    @flask_app.route("/health", methods=["GET"])
    def healthcheck():
        return {"status": "ok", "app": "lyrion-dashboard", "version": flask_app.config["VERSION"]}, 200

    @flask_app.route("/log-level", methods=["GET", "POST"])
    def log_level():
        # Unauthenticated like the rest of the app (trusted LAN): the worst a
        # caller can do is make the logs verbose until the next restart.
        if request.method == "POST":
            wanted = request.values.get("level") or (request.get_json(silent=True) or {}).get("level")
            previous = current_level()
            if not set_level(wanted):
                return {"error": f"level must be one of {', '.join(LEVELS)}"}, 400
            log.info("log level %s -> %s", previous, current_level())
        return {"level": current_level(), "default": default_level()}, 200

    @flask_app.after_request
    def set_security_headers(response):
        # Everything the page needs is same-origin; nosniff also covers whatever
        # lands in /files/.
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        return response

    flask_app.register_blueprint(nowplaying_bp)
    flask_app.register_blueprint(custom_bp)

    return flask_app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=1111)  # nosec
