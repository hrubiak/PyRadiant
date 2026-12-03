"""Report every widget in the main window whose content does not fit.

Clipping has crept in across panels because nothing checked for it. This
walks the real widget tree, compares each widget's actual size against the
size it says it needs, and prints what is cut off, grouped by panel.

    python3 tests/audit_gui_clipping.py            # startup state
    python3 tests/audit_gui_clipping.py --filled   # with realistic content
    python3 tests/audit_gui_clipping.py --width 1100

Exits non-zero when anything is clipped, so it can gate a change once the
backlog is cleared.
"""

import argparse
import os
import sys

from PyQt6 import QtCore, QtWidgets

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Deliberately NOT the offscreen platform by default: it brings its own
# style and a 9 pt font, where macOS uses 13 pt. Measuring at 9 pt reported
# a clean bill of health while the real app was clipping. Windows are laid
# out with WA_DontShowOnScreen, so nothing appears on the user's display.
if os.environ.get('PYRADIANT_AUDIT_OFFSCREEN'):
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from pyradiant.widget.MainWidget import MainWidget          # noqa: E402
from pyradiant.widget.CustomWidgets import ElidingLabel     # noqa: E402
from pyradiant.widget.DataHistoryWidget import dataHistoryWidget  # noqa: E402,E501

# Widgets whose job is to be resizable and scroll/elide their own content.
SELF_MANAGING = (
    QtWidgets.QScrollArea, QtWidgets.QAbstractScrollArea, QtWidgets.QSplitter,
    QtWidgets.QTabWidget, QtWidgets.QStackedWidget, QtWidgets.QLineEdit,
    QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit, QtWidgets.QComboBox,
)

# Text long enough to expose a too-narrow cell, keyed by widget attribute
# name on TemperatureWidget.
SAMPLE_TEXT = {
    'ds_calibration_filename_lbl': '20250915_Pt-wire_calibration_PIMAX4.spe',
    'us_calibration_filename_lbl': '20250220-calibration_Up_WLamp-2.5amp.spe',
    'ds_calibration_mode_lbl': '(full-chip, auto-adapted)',
    'us_calibration_mode_lbl': '(full-chip, auto-adapted)',
    'ds_calibration_fileinfo_lbl':
        'collected 2025-09-15 13:42 · PI-MAX4 · 0.5 s · gain 2 · 5 frames',
    'us_calibration_fileinfo_lbl':
        'file dated 2026-11-12 09:05 · PI-MAX4 · 1.2 s · gain 1 · 32 frames',
    'ds_standard_filename_lbl': '20250213_Dn_W-lamp_averaged_output_2.5amp.txt',
    'us_standard_filename_lbl': '20250213_Up_W-lamp_averaged_output_2.5amp.txt',
    'filename_lbl': '20250709-melt-exp_00101.spe',
}


def apply_app_theme(app):
    """Set up the app exactly as run_pyradiant() does.

    PyRadiant runs under pyqtdarktheme, whose stylesheet adds padding to
    almost every control. Measuring without it understates every width by a
    wide margin -- it is the difference between "everything fits" and the
    sidebar scrolling sideways, so these tools must not skip it.
    """
    import qdarktheme
    qdarktheme.setup_theme('dark', custom_colors={'primary': '#4DDECD'})
    return app


def lay_out_offscreen(window, app, width=None, height=None, passes=10):
    """Lay a window out fully without putting it on the user's screen."""
    window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    if width is not None:
        window.resize(width, height)
    window.show()
    for _ in range(passes):
        app.processEvents()
    return window


def panel_of(widget):
    """Nearest enclosing QGroupBox title, for grouping the report."""
    node = widget.parent()
    while node is not None:
        if isinstance(node, QtWidgets.QGroupBox) and node.title():
            return node.title()
        node = node.parent()
    return '(top level)'


def describe(widget):
    text = ''
    if hasattr(widget, 'full_text'):
        text = widget.full_text()
    elif hasattr(widget, 'text'):
        try:
            text = widget.text()
        except TypeError:
            text = ''
    text = ' '.join(str(text).split())
    return text[:52]


#: Room a button needs around its label/icon before text starts to be cut.
BUTTON_PADDING = 12
#: Slack on the button estimate below -- it is an estimate of the style's
#: metrics, not the style's own number, so a pixel or two either way is noise.
BUTTON_TOLERANCE = 2


def button_clipped(widget):
    """Clipping test for buttons, measured from the label rather than the hint.

    Covers check boxes and radio buttons too; their indicator is folded into
    the icon allowance.
    """
    metrics = widget.fontMetrics()
    text = widget.text()
    has_icon = not widget.icon().isNull()
    icon = widget.iconSize()
    need_w = 0
    need_h = 4
    if text:
        # A labelled button wants real breathing room around its words.
        need_w += metrics.horizontalAdvance(text.replace('&', '')) + BUTTON_PADDING
        need_h = max(need_h, metrics.height() + 4)
    if has_icon:
        # An icon-only button is routinely made square and snug; only a
        # couple of pixels of margin are needed before the glyph is cut.
        need_w += icon.width() + (4 if text else 6)
        need_h = max(need_h, icon.height() + 6)
    if widget.width() < need_w - BUTTON_TOLERANCE:
        cause = 'capped' if widget.maximumWidth() < need_w else 'squeezed'
        return 'horizontal', widget.width(), need_w, cause
    if widget.height() < need_h - BUTTON_TOLERANCE:
        cause = 'capped' if widget.maximumHeight() < need_h else 'squeezed'
        return 'vertical', widget.height(), need_h, cause
    return None


def clipped(widget):
    """(axis, have, need, cause) when content does not fit, else None.

    The test is against *minimumSizeHint*, not sizeHint: a widget below its
    minimum hint is genuinely cut off, whereas one between the two is merely
    tighter than it would like, which is normal and fine in a resizable
    layout. `cause` is 'capped' when the widget's own maximum size is what
    holds it under -- a hard-coded number that is now too small -- and
    'squeezed' when the parent layout simply had no room to give.
    """
    if isinstance(widget, ElidingLabel) and widget.wordWrap():
        # Eliding labels shrink by design horizontally; only a too-short
        # cell, which hides a wrapped line outright, counts.
        need = widget.heightForWidth(widget.width())
        if widget.height() < need:
            return 'vertical', widget.height(), need, 'squeezed'
        return None
    if isinstance(widget, SELF_MANAGING):
        return None
    if isinstance(widget, QtWidgets.QAbstractButton):
        # A QPushButton's minimumSizeHint is floored at a style-mandated
        # ~80 px regardless of its label, so a deliberately narrow icon or
        # arrow button would read as clipped. Measure the content instead.
        return button_clipped(widget)
    # setFixedSize widgets (status dots, icons) are meant to be that size.
    fixed_w = widget.minimumWidth() == widget.maximumWidth()
    fixed_h = widget.minimumHeight() == widget.maximumHeight()
    need = widget.minimumSizeHint()
    if not fixed_w and need.width() > 0 and widget.width() < need.width():
        cause = 'capped' if widget.maximumWidth() < need.width() else 'squeezed'
        return 'horizontal', widget.width(), need.width(), cause
    if not fixed_h and need.height() > 0 and widget.height() < need.height():
        cause = 'capped' if widget.maximumHeight() < need.height() else 'squeezed'
        return 'vertical', widget.height(), need.height(), cause
    return None


def scan(root, label, tight=False):
    """Print every clipped widget under `root`. Returns the count."""
    findings = {}
    for widget in root.findChildren(QtWidgets.QWidget):
        if not widget.isVisible() or widget.width() <= 0:
            continue
        verdict = clipped(widget)
        if verdict is None:
            continue
        axis, have, need, cause = verdict
        findings.setdefault(panel_of(widget), []).append(
            (type(widget).__name__, axis, cause, have, need, describe(widget)))

    total = sum(len(v) for v in findings.values())
    print(f'{label} ({root.width()}x{root.height()})'
          f' — {total} clipped widget(s) in {len(findings)} panel(s)\n')
    for panel in sorted(findings):
        print(f'  {panel}')
        for kind, axis, cause, have, need, text in sorted(findings[panel]):
            short = f' {text!r}' if text else ''
            print(f'      {kind:<20} {axis:<10} {cause:<8} '
                  f'{have:>4} < {need:<4} (-{need - have}px){short}')
        print()

    if tight:
        cramped = []
        for widget in root.findChildren(QtWidgets.QWidget):
            if (not widget.isVisible() or widget.width() <= 0
                    or isinstance(widget, SELF_MANAGING)
                    or widget.minimumWidth() == widget.maximumWidth()):
                continue
            want = widget.sizeHint().width()
            if want > 0 and widget.width() < want:
                cramped.append((want - widget.width(), type(widget).__name__,
                                panel_of(widget), widget.width(), want))
        print(f'  below preferred width ({len(cramped)}), widest shortfall '
              f'first — not clipped, just cramped:')
        for short_by, kind, panel, have, want in sorted(cramped,
                                                        reverse=True)[:15]:
            print(f'      {kind:<28} {panel:<24} {have:>5} < {want:<5} '
                  f'(-{short_by}px)')
        print()
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--width', type=int, default=1300)
    ap.add_argument('--height', type=int, default=700)
    ap.add_argument('--filled', action='store_true',
                    help='populate dynamic labels with realistic text first')
    ap.add_argument('--all-panels', action='store_true',
                    help='also lay out the mode-dependent panels (kinetics, '
                         'Photron cal) that are hidden at startup')
    ap.add_argument('--tight', action='store_true',
                    help='also list widgets below their preferred size '
                         '(legal, but a hint that the column is cramped)')
    args = ap.parse_args()

    app = QtWidgets.QApplication([])
    apply_app_theme(app)
    win = lay_out_offscreen(MainWidget(), app, args.width, args.height)

    if args.all_panels:
        # Kinetics and Photron panels only exist on screen in those modes,
        # so a default-state audit never measures them.
        for box in win.findChildren(QtWidgets.QGroupBox):
            box.setVisible(True)
        for _ in range(5):
            app.processEvents()

    if args.filled:
        tw = win.temperature_widget
        for attr, text in SAMPLE_TEXT.items():
            widget = getattr(tw, attr, None)
            if widget is not None:
                widget.setText(text)
        for _ in range(5):
            app.processEvents()

    print(f'{app.platformName()} / {app.style().objectName()} style / '
          f'{app.font().family()} {app.font().pointSizeF():g} pt\n')

    total = 0
    # Each tab in turn: a hidden tab is never laid out, so clipping in the
    # Spectrum tab would go unseen if only the default tab were checked.
    tabs = win.temperature_widget.tab_widget
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        for _ in range(5):
            app.processEvents()
        label = f'main window, "{tabs.tabText(index)}" tab'
        if args.filled:
            label += ' (filled)'
        total += scan(win, label, tight=args.tight)
    tabs.setCurrentIndex(0)

    # The Connections dialog: built up front, shown on demand.
    dialog = win.temperature_widget.connections_dialog
    lay_out_offscreen(dialog, app)
    for index in range(dialog.tabs.count()):
        dialog.tabs.setCurrentIndex(index)
        for _ in range(5):
            app.processEvents()
        total += scan(dialog,
                      f'connections dialog, "{dialog.tabs.tabText(index)}" tab')
    dialog.hide()

    # Secondary windows. They are owned by the controllers, not the main
    # widget, so build them standalone rather than running the whole app
    # (which would claim the ZMQ port).
    log_win = dataHistoryWidget()
    lay_out_offscreen(log_win, app)
    for _ in range(5):
        app.processEvents()
    total += scan(log_win, 'temperature log window', tight=args.tight)

    label_win = getattr(log_win, 'label_window', None)
    if label_win is not None:
        lay_out_offscreen(label_win, app)
        for _ in range(5):
            app.processEvents()
        total += scan(label_win, 'spectrum label window', tight=args.tight)
        label_win.hide()
    log_win.hide()

    print(f'TOTAL: {total} clipped widget(s)')
    return 1 if total else 0


if __name__ == '__main__':
    sys.exit(main())
