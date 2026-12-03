"""How much width each settings panel demands, against the real session.

The offscreen audit builds an empty MainWidget; several panels only reach
their true width once a configuration is loaded (file names, Photron cal
controls, one button per configuration). This drives the real controller so
the numbers are the ones the user actually sees, and reports every panel
over the SIDEBAR_WIDTH budget.

    python3 tests/measure_sidebar_budget.py        # at 13 pt (macOS)
    python3 tests/measure_sidebar_budget.py 10    # at another UI size
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Deliberately NOT the offscreen platform: it brings its own style and a 9 pt
# font, and at 9 pt the sidebar measured as fitting while the real app was
# scrolling sideways. Run under the platform's real style and font, and keep
# the window off the user's screen with WA_DontShowOnScreen, which lays out
# and renders normally without ever mapping a window.
if os.environ.get('PYRADIANT_AUDIT_OFFSCREEN'):
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PyQt6 import QtCore, QtGui, QtWidgets                     # noqa: E402

from pyradiant.widget.CustomWidgets import SIDEBAR_WIDTH       # noqa: E402

#: Override the UI point size (first argument); by default use the
#: platform's own, which is what the user actually sees.
FONT_PT = None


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


def lay_out_offscreen(window, width, height, app, passes=20):
    """Lay a window out fully without putting it on the user's screen."""
    window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(width, height)
    window.show()
    for _ in range(passes):
        app.processEvents()
    return window


def walk(widget, budget, depth=0, out=None):
    """Report widget and, for anything over budget, the children to blame."""
    if out is None:
        out = []
    need = widget.minimumSizeHint().width()
    title = ''
    if hasattr(widget, 'title'):
        try:
            title = widget.title()
        except TypeError:
            title = ''
    out.append((depth, need, type(widget).__name__, title))
    if need <= budget or depth >= 3:
        return out
    layout = widget.layout()
    if layout is None:
        return out
    for i in range(layout.count()):
        child = layout.itemAt(i).widget()
        if child is not None and child.isVisible():
            walk(child, budget, depth + 1, out)
    return out


def main():
    from pyradiant.controller.MainController import MainController

    global FONT_PT
    if len(sys.argv) > 1:
        FONT_PT = float(sys.argv[1])

    app = QtWidgets.QApplication(sys.argv)
    apply_app_theme(app)
    if FONT_PT:
        font = QtGui.QFont(app.font())
        font.setPointSizeF(FONT_PT)
        app.setFont(font)
    controller = MainController(app)
    window = lay_out_offscreen(controller.main_widget, 1500, 850, app)

    # Kinetics and Photron panels are hidden until their mode is active, so
    # measuring only what is on screen would miss exactly the panels nobody
    # has looked at. Show everything.
    for box in window.findChildren(QtWidgets.QGroupBox):
        box.setVisible(True)
    for _ in range(15):
        app.processEvents()

    tw = window.temperature_widget
    # The scroll bar eats into the budget the panels actually get.
    viewport = tw.scroll_area.viewport().width()
    budget = viewport - 2 * tw._other_settings_widget_layout.contentsMargins().left()

    print(f'sidebar pinned at {SIDEBAR_WIDTH}px; viewport {viewport}px; '
          f'panel budget {budget}px\n'
          f'{app.platformName()} / {app.style().objectName()} style / '
          f'{app.font().family()} {app.font().pointSizeF():g} pt\n')

    layout = tw._other_settings_widget_layout
    over = []
    for i in range(layout.count()):
        panel = layout.itemAt(i).widget()
        if panel is None or not panel.isVisible():
            continue
        rows = walk(panel, budget)
        if rows[0][1] > budget:
            over.append(rows)

    headroom = sorted(
        ((layout.itemAt(i).widget().minimumSizeHint().width(),
          type(layout.itemAt(i).widget()).__name__)
         for i in range(layout.count())
         if layout.itemAt(i).widget() is not None
         and layout.itemAt(i).widget().isVisible()),
        reverse=True)[:5]
    print('widest panels:')
    for need, name in headroom:
        print(f'  {need:>4}  {name}  ({budget - need:+d} px)')
    print()

    if not over:
        print('every panel fits the budget.')
        return 0

    print(f'{len(over)} panel(s) over budget '
          f'(indented lines are the children to blame):\n')
    for rows in over:
        for depth, need, kind, title in rows:
            if depth and need <= budget:
                continue
            flag = '  <-- over' if need > budget else ''
            name = f'{kind} {title!r}' if title else kind
            print(f'  {"    " * depth}{need:>4}  {name}{flag}')
        print()
    return 1


if __name__ == '__main__':
    sys.exit(main())
