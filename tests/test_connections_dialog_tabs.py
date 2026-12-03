"""Connections dialog: every tab stays reachable.

The dialog greys out the tab of a panel whose service is unavailable (the
EPICS panel hides itself when PyEpics is missing). That used to be done with
an event filter watching hide events -- but a widget is also sent a hide
event when its tab stops being the current one, so simply selecting a tab
disabled the one you came from.

Run from the repo root:  python3 tests/test_connections_dialog_tabs.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6 import QtCore, QtWidgets                            # noqa: E402

_results = []


def check(condition, label, detail=''):
    _results.append(bool(condition))
    print(f'[{"ok" if condition else "FAIL"}] {label}'
          + (f'\n         {detail}' if detail and not condition else ''))


def tab_states(dialog):
    return {dialog.tabs.tabText(i): dialog.tabs.isTabEnabled(i)
            for i in range(dialog.tabs.count())}


def settle(app, passes=8):
    for _ in range(passes):
        app.processEvents()


def main():
    import qdarktheme
    # TemperatureWidget needs its parent to supply the configuration widget,
    # so build the real main window rather than the panel on its own.
    from pyradiant.widget.MainWidget import MainWidget

    app = QtWidgets.QApplication(sys.argv)
    qdarktheme.setup_theme('dark', custom_colors={'primary': '#4DDECD'})

    window = MainWidget()
    window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    window.resize(1300, 800)
    window.show()
    settle(app)
    widget = window.temperature_widget

    dialog = widget.connections_dialog
    dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    widget.show_connections_dialog()
    settle(app)

    check(len(tab_states(dialog)) == 3,
          'the dialog has a tab per connection panel',
          f'got {list(tab_states(dialog))}')
    check(all(tab_states(dialog).values()),
          'all tabs start enabled', f'got {tab_states(dialog)}')

    # Visit each tab in turn, then cycle back and forth.
    for index in list(range(dialog.tabs.count())) + [2, 0, 1, 2, 0]:
        name = dialog.tabs.tabText(index)
        dialog.tabs.setCurrentIndex(index)
        settle(app)
        states = tab_states(dialog)
        check(all(states.values()),
              f'selecting {name!r} leaves every tab reachable',
              f'got {states}')

    dialog.reject()
    settle(app)
    widget.show_connections_dialog()
    settle(app)
    check(all(tab_states(dialog).values()),
          'closing and reopening leaves every tab reachable',
          f'got {tab_states(dialog)}')

    # The case the feature exists for: a panel that hides itself because its
    # service is unavailable gets its tab greyed out, and only its own.
    widget.epics_gb.hide()
    dialog.reject()
    settle(app)
    widget.show_connections_dialog()
    settle(app)
    states = tab_states(dialog)
    check(states['EPICS'] is False,
          'a panel that hides itself greys out its tab', f'got {states}')
    check(states['ZMQ Worker'] and states['epicsLogger'],
          'the other tabs are unaffected by it', f'got {states}')

    widget.epics_gb.show()
    dialog.reject()
    settle(app)
    widget.show_connections_dialog()
    settle(app)
    check(all(tab_states(dialog).values()),
          'the tab comes back when the panel does',
          f'got {tab_states(dialog)}')

    ok = all(_results)
    print('\nPASS' if ok else '\nFAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
