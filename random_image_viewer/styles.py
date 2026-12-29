from random_image_viewer.platform_utils import is_windows_dark_mode

DARK_STYLESHEET = """
QWidget { background-color: #232629; color: #b7bcc1; font-size: 11px; }
QLabel, QCheckBox, QSpinBox, QListWidget, QToolButton { font-size: 11px; color: #b7bcc1; }
QStatusBar { font-size: 10px; color: #888; }
QSplitter::handle { background: #232629; border: none; height: 1px; }
QPushButton, QToolButton {
    background: transparent;
    color: #c7ccd1;
    border: none;
    border-radius: 4px;
    min-width: 24px;
    min-height: 24px;
    font-size: 13px;
    padding: 0 2px;
}
QPushButton:hover, QToolButton:hover { background: #2e3034; }
QPushButton:checked, QToolButton:checked { background: rgba(255, 255, 255, 102); border: 1px solid rgba(255, 255, 255, 140); color: #fff; }
QPushButton:checked:hover, QToolButton:checked:hover { background: rgba(255, 255, 255, 125); }
QListWidget::item:selected { background: #354e6e; color: #fff; }
QCheckBox:checked { color: #424242; }
QSlider::groove:horizontal {
    background: #35383b;
    height: 6px;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #b7bcc1;
    width: 14px;
    height: 14px;
    border-radius: 7px;
    margin: -4px 0;
}
QSlider::handle:horizontal:hover {
    background: #424242;
}
QSpinBox {
    background: #35383b;
    border: 1px solid #4a4d50;
    border-radius: 3px;
    padding: 2px;
    selection-background-color: #424242;
}
QToolBar::separator {
    background: #35383b;
    width: 1px;
    margin: 0 4px;
}
QToolBar {
    border: none;
    background: #232629;
}
QMenu {
    background: #232629;
    border: 1px solid #35383b;
    color: #b7bcc1;
}
QMenu::item {
    padding: 4px 20px;
    background: transparent;
}
QMenu::item:selected {
    background: #424242;
    color: #fff;
}
QMenu::separator {
    height: 1px;
    background: #35383b;
    margin: 2px 0;
}
QComboBox QAbstractItemView {
    background: #232629;
    color: #c7ccd1;
    border: 1px solid #35383b;
    outline: 0;
    selection-background-color: #424242;
    selection-color: #fff;
}
"""

# The new look (see look.py): dark graphite, hairlines, light grey for what is on.
# Sizes and paddings are the classic ones on purpose - the saved panel
# layouts are in pixels - so only colours, corners and slim scroll bars change.
GRAPHITE_STYLESHEET = """
QWidget { background-color: #17181B; color: #C9CCD2; font-size: 11px; }
QLabel, QCheckBox, QSpinBox, QListWidget, QToolButton { font-size: 11px; color: #C9CCD2; }
/* text and sliders take the colour of whatever they sit on (the tool windows are a shade lighter) */
QLabel, QCheckBox, QRadioButton, QSlider { background: transparent; }
QStatusBar { font-size: 10px; color: #A4A9B2; background: #1F2125; border-top: 1px solid #2C2F35; }
QStatusBar QLabel, QStatusBar QWidget { background: transparent; }
QStatusBar::item { border: none; }
QSplitter::handle { background: #17181B; border: none; height: 1px; }
QPushButton, QToolButton {
    background: transparent;
    color: #D5D8DD;
    border: none;
    border-radius: 6px;
    min-width: 24px;
    min-height: 24px;
    font-size: 13px;
    padding: 0 2px;
}
QPushButton:hover, QToolButton:hover { background: #2A2D32; }
QPushButton:checked, QToolButton:checked { background: rgba(197, 200, 206, 56); border: 1px solid rgba(197, 200, 206, 170); color: #fff; }
QPushButton:checked:hover, QToolButton:checked:hover { background: rgba(197, 200, 206, 84); }
QListWidget::item:selected { background: rgba(197, 200, 206, 56); color: #fff; }
QCheckBox:checked { color: #E6E7EA; }
QSlider::groove:horizontal {
    background: #33363D;
    height: 6px;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #C5C8CE;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #ffffff;
    width: 6px;
    height: 14px;
    border-radius: 3px;
    margin: -4px 0;
}
QSlider::handle:horizontal:hover {
    background: #ffffff;
}
QSlider::sub-page:horizontal:disabled { background: #4A4D54; }
QSlider::handle:horizontal:disabled { background: #6B6F78; }
QSpinBox {
    background: #1F2125;
    border: 1px solid #2C2F35;
    border-radius: 5px;
    padding: 2px;
    selection-background-color: rgba(197, 200, 206, 110);
}
QToolBar::separator {
    background: #2C2F35;
    width: 1px;
    margin: 0 4px;
}
QToolBar {
    border: none;
    background: #1F2125;
}
QMenu {
    background: #1F2125;
    border: 1px solid #3A3D44;
    color: #D5D8DD;
    padding: 4px;
}
QMenu::item {
    padding: 5px 22px;
    background: transparent;
    border-radius: 5px;
}
QMenu::item:selected {
    background: #2F3238;
    color: #fff;
}
QMenu::item:disabled { color: #7E848E; }
QMenu::separator {
    height: 1px;
    background: #2C2F35;
    margin: 4px 6px;
}
QComboBox QAbstractItemView {
    background: #1F2125;
    color: #D5D8DD;
    border: 1px solid #3A3D44;
    outline: 0;
    selection-background-color: #2F3238;
    selection-color: #fff;
}
QToolTip {
    background: #1F2125;
    color: #E6E7EA;
    border: 1px solid #3A3D44;
    padding: 4px 6px;
}
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #3A3D44; border-radius: 4px; min-height: 28px; margin: 1px; }
QScrollBar::handle:horizontal { background: #3A3D44; border-radius: 4px; min-width: 28px; margin: 1px; }
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover { background: #50545C; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def glass_stylesheet():
    """Graphite recoloured: light blue for what is on, thin sliders with a
    round knob, and the text buttons as chips."""
    from random_image_viewer import look
    css = GRAPHITE_STYLESHEET.replace(look.ACTIVE_RGB, look.GLASS_ACTIVE_RGB)
    css = css.replace(look.ACTIVE, look.GLASS_ACTIVE)
    return css + """
QSlider::groove:horizontal { background: rgba(255, 255, 255, 30); height: 4px; border-radius: 2px; }
QSlider::sub-page:horizontal { border-radius: 2px; }
QSlider::handle:horizontal { background: #EAF4FE; width: 10px; height: 10px; border-radius: 5px; margin: -3px 0; }
QSlider::handle:horizontal:hover { background: #ffffff; }
QPushButton { background: rgba(255, 255, 255, 20); border-radius: 12px; }
QPushButton:hover { background: rgba(255, 255, 255, 40); }
QPushButton:checked { background: rgba(108, 184, 245, 70); border: 1px solid rgba(108, 184, 245, 190); }
QPushButton:disabled { background: rgba(255, 255, 255, 8); color: #6B6F78; }
QSpinBox { border-radius: 8px; }
/* a flat button is a heading or a bare glyph, not a chip */
QPushButton:flat { border-radius: 0; background: transparent; }
QComboBox { background: rgba(255, 255, 255, 18); border: none; border-radius: 8px; padding: 3px 8px; }
QComboBox:hover { background: rgba(255, 255, 255, 34); }
"""


LIGHT_STYLESHEET = """
QWidget { background-color: #ffffff; color: #333333; font-size: 11px; }
QLabel, QCheckBox, QSpinBox, QListWidget, QToolButton { font-size: 11px; color: #333333; }
QStatusBar { font-size: 10px; color: #666; }
QSplitter::handle { background: #e0e0e0; border: none; height: 1px; }
QPushButton, QToolButton {
    background: transparent;
    color: #333333;
    border: none;
    border-radius: 4px;
    min-width: 24px;
    min-height: 24px;
    font-size: 13px;
    padding: 0 2px;
}
QPushButton:hover, QToolButton:hover { background: #e6e6e6; }
QPushButton:checked, QToolButton:checked { background: #0078d4; color: #fff; }
QListWidget::item:selected { background: #0078d4; color: #fff; }
QCheckBox:checked { color: #0078d4; }
QSlider::groove:horizontal {
    background: #e0e0e0;
    height: 6px;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #666666;
    width: 14px;
    height: 14px;
    border-radius: 7px;
    margin: -4px 0;
}
QSlider::handle:horizontal:hover {
    background: #0078d4;
}
QSpinBox {
    background: #ffffff;
    border: 1px solid #cccccc;
    border-radius: 3px;
    padding: 2px;
    selection-background-color: #0078d4;
}
QToolBar::separator {
    background: #cccccc;
    width: 1px;
    margin: 0 4px;
}
QToolBar {
    border: none;
    background: #f5f5f5;
}
QMenu {
    background: #ffffff;
    border: 1px solid #cccccc;
    color: #333333;
}
QMenu::item {
    padding: 4px 20px;
    background: transparent;
}
QMenu::item:selected {
    background: #0078d4;
    color: #fff;
}
QMenu::separator {
    height: 1px;
    background: #cccccc;
    margin: 2px 0;
}
QComboBox QAbstractItemView {
    background: #ffffff;
    color: #333333;
    border: 1px solid #cccccc;
    outline: 0;
    selection-background-color: #0078d4;
    selection-color: #fff;
}
"""


def get_adaptive_stylesheet():
    """Get stylesheet based on OS theme"""
    if is_windows_dark_mode():
        from random_image_viewer import look
        if look.is_glass():
            return glass_stylesheet()
        return GRAPHITE_STYLESHEET if look.is_graphite() else DARK_STYLESHEET
    else:
        return LIGHT_STYLESHEET
