"""Palette taken from the FokalDesk logo. Red is reserved for live and recording."""
from ..look import ASSETS

BG, PANEL, RAISED, LINE = "#16181D", "#1C1F25", "#272B33", "#363C47"
TEXT, DIM, RED, OKC, WARNC = "#ECEEF1", "#98A1AE", "#E63A47", "#5DBB8A", "#E0A24B"

QSS = f"""
* {{ font-family: Inter, 'Noto Sans Devanagari'; font-size: 13px; color: {TEXT}; }}
QWidget#root, QDialog {{ background: {BG}; }}
QWidget#panel, QScrollArea, QWidget#page {{ background: {PANEL}; border: none; }}
QWidget#rail, QWidget#top {{ background: {BG}; }}
QLabel {{ background: transparent; padding: 0; margin: 0; }}
QLabel[dim="true"] {{ color: {DIM}; font-size: 12px; }}
QLabel[head="true"] {{ font-size: 18px; font-weight: 600; }}
QLabel[sect="true"] {{ font-weight: 600; margin-top: 12px; padding: 0; }}
QPushButton {{ background: {RAISED}; border: 1px solid transparent; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ background: {LINE}; }}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 1px solid {DIM}; }}
QPushButton:disabled {{ color: #5F6875; }}
QPushButton[main="true"] {{ background: {TEXT}; color: {BG}; font-weight: 600; }}
QPushButton[main="true"]:hover {{ background: #FFFFFF; }}
QPushButton[live="true"] {{ background: {RED}; color: white; font-weight: 600; }}
QPushButton[scene="true"] {{ padding: 9px 8px; background: transparent; color: {DIM}; border-radius: 0;
    border-bottom: 2px solid {LINE}; }}
QPushButton[scene="true"]:hover {{ color: {TEXT}; }}
QPushButton[scene="true"]:checked {{ color: {TEXT}; font-weight: 600; border-bottom: 2px solid {TEXT}; }}
QPushButton[nav="true"] {{ background: transparent; color: {DIM}; text-align: left; padding: 10px 14px; border-radius: 6px; }}
QPushButton[nav="true"]:hover {{ color: {TEXT}; }}
QPushButton[nav="true"]:checked {{ background: {RAISED}; color: {TEXT}; font-weight: 600; }}
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox {{ background: {BG}; border: 1px solid {LINE}; border-radius: 6px; padding: 6px 9px;
    selection-background-color: {LINE}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url({ASSETS}/chevron.png); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {RAISED}; border: 1px solid {LINE}; selection-background-color: {LINE}; outline: 0; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {DIM}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {TEXT}; }}
QSlider::handle:horizontal:focus {{ background: white; border: 2px solid {DIM}; width: 12px; height: 12px; border-radius: 8px; margin: -6px 0; }}
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{ background: #4A515D; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 30px; margin: 1px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QListWidget {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 6px; outline: 0; }}
QListWidget::item {{ padding: 10px; }}
QListWidget::item:selected {{ background: {LINE}; }}
QProgressBar {{ background: {LINE}; border: none; border-radius: 3px; }}
QProgressBar::chunk {{ background: {TEXT}; border-radius: 3px; }}
QListWidget::indicator {{ width: 14px; height: 14px; border: 1px solid {DIM}; border-radius: 3px; background: {BG}; }}
QListWidget::indicator:checked {{ background: {RED}; border-color: {RED}; }}
QMessageBox {{ background: {BG}; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px; }}
"""
