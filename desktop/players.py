"""The video players installed on this machine, and starting one on a file."""
import os
import subprocess
import threading

from gi.repository import Gio, GLib


def content_type(name):
    return Gio.content_type_guess(name, None)[0]


def installed(name="video.mkv"):
    """Desktop apps that play this kind of video, best first. Editors and converters open videos too, so only
    those in the Player category count."""
    return [a for a in Gio.AppInfo.get_all_for_type(content_type(name))
            if "Player" in (a.get_categories() or "").split(";") and not a.get_boolean("Terminal")]


def default(name="video.mkv"):
    """The system's default for this kind of video, else any player."""
    app = Gio.AppInfo.get_default_for_type(content_type(name), False)
    return app or next(iter(installed(name)), None)


def find(app_id, name="video.mkv"):
    return next((a for a in installed(name) if a.get_id() == app_id), None) if app_id else None


def command(exec_line, path):
    """A desktop entry's Exec line with its field codes filled in for one file.

    Not Gio's own launch(): it turns a path on the GNOME mount back into its smb:// address, which the player
    then opens with its own SMB client, asking for a login. The mounted path needs neither."""
    uri = GLib.filename_to_uri(path, None)
    argv, filled = [], False
    for word in GLib.shell_parse_argv(exec_line)[1]:
        if word in ("%f", "%F", "%u", "%U"):
            argv.append(path if word in ("%f", "%F") else uri)
            filled = True
        elif word not in ("%i", "%c", "%k"):
            argv.append(word.replace("%%", "%"))
    return argv if filled else argv + [path]


def play(app, path, token=None, failed=lambda: None):
    """Starts the player in its own session, so closing Media Shelf leaves it playing. failed() is called from
    a thread if the player gives up within a few seconds. token lets its window take the focus on Wayland."""
    env = dict(os.environ, **({"XDG_ACTIVATION_TOKEN": token, "DESKTOP_STARTUP_ID": token} if token else {}))
    process = subprocess.Popen(command(app.get_commandline(), path), env=env, start_new_session=True,
                               cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def watch():
        try:
            if process.wait(5):
                failed()
        except subprocess.TimeoutExpired:
            process.wait()

    threading.Thread(target=watch, daemon=True).start()
