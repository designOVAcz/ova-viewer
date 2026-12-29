"""What the app is called and what it is for, in one line - said the same everywhere
(the window's title, the welcome card, the README)."""

NAME = "Ova Viewer"
TAGLINE = "Study from your pictures: view, time, paint."


def title(rest=""):
    """The window's title: the name and what is open, or the name and the line."""
    return f"{NAME} - {rest}" if rest else f"{NAME} - {TAGLINE}"
