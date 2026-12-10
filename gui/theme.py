"""Couleurs et feuille de style. Tout l'aspect visuel est réglé ici."""
from __future__ import annotations

BG = "#0e1116"          # fond de la fenêtre
SURFACE = "#161a22"     # cartes
SURFACE_2 = "#1d222c"   # champs, survol
BORDER = "#272d39"
TEXT = "#e7eaf0"
MUTED = "#8c95a6"
ACCENT = "#6d8cff"
ACCENT_HOVER = "#839dff"
DANGER = "#f06a6a"
DANGER_HOVER = "#f48484"

STATE_COLORS = {
    "ok": "#3ecf8e",
    "simulated": "#5aa9ff",
    "starting": "#f2b84b",
    "warning": "#f2b84b",
    "error": "#f06a6a",
    "stopped": "#8c95a6",
    "off": "#4a5263",
}
STATE_LABELS = {
    "ok": "En marche",
    "simulated": "Simulé",
    "starting": "Démarrage",
    "warning": "Alerte",
    "error": "Erreur",
    "stopped": "Arrêté",
    "off": "Désactivé",
}

# une couleur par capteur, reprise sur ses cartes et ses courbes
DEVICE_COLORS = {"camera": "#f2b84b", "radar": "#2ec4b6", "bracelet": "#a58bff"}
FALLBACK_COLORS = ["#a58bff", "#2ec4b6", "#f2b84b", "#ff7aa8", "#7bd389"]
CHANNEL_COLORS = ["#ff7a7a", "#7bd389", "#6d8cff", "#f2b84b", "#c792ea", "#2ec4b6"]

LEVEL_COLORS = {"info": MUTED, "marker": ACCENT, "warning": STATE_COLORS["warning"], "error": DANGER}


def device_color(device_id: str, index: int = 0) -> str:
    return DEVICE_COLORS.get(device_id, FALLBACK_COLORS[index % len(FALLBACK_COLORS)])


QSS = f"""
* {{
    font-family: "Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
    font-size: 10pt;
    color: {TEXT};
}}
QMainWindow, QWidget#Page {{ background: {BG}; }}
QWidget#Header {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}

QFrame#Card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QLabel#Title {{ font-size: 15pt; font-weight: 600; }}
QLabel#H2 {{ font-size: 11.5pt; font-weight: 600; }}
QLabel#Muted {{ color: {MUTED}; }}
QLabel#Small {{ color: {MUTED}; font-size: 9pt; }}
QLabel#Clock {{ font-size: 20pt; font-weight: 600; font-family: "Cascadia Mono", "Consolas", "SF Mono", monospace; }}
QLabel#StepLabel {{ font-size: 18pt; font-weight: 600; }}
QLabel#Error {{ color: {DANGER}; }}
QLabel#Kbd {{
    color: {MUTED}; background: {BG}; border: 1px solid {BORDER}; border-radius: 5px;
    padding: 1px 6px; font-size: 8.5pt; font-family: "Cascadia Mono", "Consolas", "SF Mono", monospace;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {SURFACE_2};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 20px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QLineEdit[invalid="true"] {{ border-color: {DANGER}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT};
}}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; }}

QPushButton {{
    background: {SURFACE_2};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 14px;
}}
QPushButton:hover {{ border-color: {MUTED}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: {MUTED}; border-color: {SURFACE_2}; }}
QPushButton#Primary {{ background: {ACCENT}; border: none; color: white; font-weight: 600; padding: 9px 20px; }}
QPushButton#Primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#Primary:disabled {{ background: {SURFACE_2}; color: {MUTED}; }}
QPushButton#Danger {{ background: {DANGER}; border: none; color: white; font-weight: 600; padding: 9px 20px; }}
QPushButton#Danger:hover {{ background: {DANGER_HOVER}; }}
QPushButton#Marker {{ padding: 0; }}
QPushButton#Ghost {{ background: transparent; border: none; color: {MUTED}; padding: 4px 8px; }}
QPushButton#Ghost:hover {{ color: {TEXT}; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border-radius: 4px; border: 1px solid {MUTED}; background: {SURFACE_2};
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QProgressBar {{ background: {SURFACE_2}; border: none; border-radius: 4px; height: 8px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}

QListWidget {{ background: transparent; border: none; }}
QListWidget::item {{ padding: 3px 2px; border: none; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 24px; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; }}
QScrollBar::handle:horizontal {{ background: {BORDER}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu {{ background: {SURFACE_2}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT}; }}
QMessageBox, QInputDialog, QDialog {{ background: {SURFACE}; }}
"""
