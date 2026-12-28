"""The bot's screens: one module per subject, each a view that draws its own message.

Opening something from a screen sends a new message only the user sees and
leaves the screen where it was, so "back" is simply the message above.
Screens open each other, hence ``from . import routes`` rather than names.
"""
