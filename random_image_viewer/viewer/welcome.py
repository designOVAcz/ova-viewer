"""👋 The welcome card (widgets/welcome_card.py): shown once at the first start, and its four
ways in started (look, practice, paint, a study session).

A part of the main window (RandomImageViewer inherits WelcomeMixin)."""
import os

from PySide6.QtCore import QTimer


class WelcomeMixin:
    def _maybe_welcome(self):
        """At a start: the card, the first time (or while its box is ticked) - not over a
        picture the app was opened with, and not in a test's copy of the app."""
        if os.environ.get('OVA_NO_WELCOME') == '1' or self.__dict__.get('current_image'):
            return
        try:
            seen = self._settings.value("welcome_seen", False, type=bool)
            again = self._settings.value("welcome_at_start", False, type=bool)
        except Exception:
            return
        if not seen or again:
            self.show_welcome()

    def show_welcome(self):
        from random_image_viewer.widgets.welcome_card import WelcomeCard
        card = self.__dict__.get('_welcome_card')
        if card is None:
            card = self._welcome_card = WelcomeCard(self)
            card.chosen.connect(self._welcome_chosen)
            card.closed.connect(self._welcome_closed)
        card.show_over(self._settings.value("welcome_at_start", False, type=bool))

    def _welcome_closed(self, again):
        self._settings.setValue("welcome_seen", True)
        self._settings.setValue("welcome_at_start", bool(again))

    def _welcome_fit(self):
        """The window changed size: the card still covers it."""
        card = self.__dict__.get('_welcome_card')
        if card is not None and card.isVisible():
            card.fit()

    def _welcome_chosen(self, key):
        # (a moment later: the card is put away first, the file dialog comes up over the window)
        QTimer.singleShot(0, lambda: self._welcome_start(key))

    def _welcome_start(self, key):
        if key == 'view':
            self.choose_folder()
        elif key == 'practice':
            self.choose_folder()
            if self._auto_advance_has_content() and not self._auto_advance_active:
                self.toggle_slideshow()
                self.status.showMessage("Slideshow on - Tab stops and starts it; its time is in the File panel", 8000)
        elif key == 'paint':
            self.new_draw_canvas()
            btn = self.__dict__.get('brush_texture_btn')
            if btn is not None and not btn.isChecked():
                btn.setChecked(True)                # the Brush window, with its presets
            self.status.showMessage("Pick a preset in the Brush window and paint. Layers > Thick oil for thick paint", 8000)
        elif key == 'study':
            self.show_study_setup()
