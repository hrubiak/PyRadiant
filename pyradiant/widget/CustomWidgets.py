# -*- coding: utf8 -*-
# Dioptas - GUI program for fast processing of 2D X-ray diffraction data
# Copyright (C) 2017  Clemens Prescher (clemens.prescher@gmail.com)
# Institute for Geology and Mineralogy, University of Cologne
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

from PyQt6 import QtCore, QtWidgets, QtGui
from math import floor, log10
import os
from .. import icons_path

# --- Layout vocabulary ------------------------------------------------------
#
# Clipping crept into this GUI because width was decided ad hoc: every group
# box in the settings sidebar carried its own setMaximumWidth(300) and every
# numeric field its own setMaximumWidth(70). Those numbers were measured once,
# on one machine, with one font. Any panel whose content later grew past the
# guess simply got cut off, and there was no single place to widen.
#
# The rules now are:
#   * panels claim no width of their own — they follow the sidebar column,
#     whose size lives here and is user-draggable;
#   * a width cap is a *preference*, applied through cap_width() so content
#     always wins over the number;
#   * text that can be arbitrarily long (file names) uses ElidingLabel, which
#     shortens with an ellipsis and keeps the full text in its tooltip.

#: Fixed width of the settings sidebar, scroll bar included. It is pinned
#: rather than resizable on purpose: the panel is meant to be unobtrusive
#: enough to leave open, so it never grows at the plots' expense. Treat it
#: as a budget -- if a panel does not fit, reflow the panel.
SIDEBAR_WIDTH = 320
#: Preferred width of a short numeric entry (ROI rows, frame numbers).
FIELD_WIDTH = 72


def tinted_group_box_style(color):
    """Stylesheet for a group box tinted to match the side/ROI it belongs to.

    Setting any QGroupBox rule locally replaces the *whole* default look of
    the box, including where Qt draws the title -- which is why these boxes
    used to show their title struck through by the frame line. Anchoring the
    title in the box's top margin puts it clear of the border again.

    `color` is any CSS colour string, e.g. "rgb(255, 215, 0)".
    """
    return (
        "QGroupBox {{ color: {c}; border: 1px solid {c};"
        " border-radius: 4px; margin-top: 8px; padding-top: 4px; }}"
        "QGroupBox::title {{ subcontrol-origin: margin;"
        " subcontrol-position: top left; left: 8px; padding: 0 3px; }}"
    ).format(c=color)


def cap_width(widget, width=FIELD_WIDTH):
    """Keep `widget` compact without ever cutting its content off.

    Use in place of a bare ``setMaximumWidth``: the cap still applies in the
    normal case, but if the widget's own size hint is larger -- a wider font,
    a different platform style, longer text -- the hint wins instead of the
    content being clipped. Returns the widget so it can be used inline.
    """
    widget.setMaximumWidth(max(width, widget.sizeHint().width()))
    return widget


class FlatButton(QtWidgets.QPushButton):
    def __init__(self, *args):
        super(FlatButton, self).__init__(*args)
        self.setFlat(True)

    def setHeight(self, height):
        self.setMinimumHeight(height)
        self.setMaximumHeight(height)

    def setWidth(self, width):
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)

class CheckableFlatButton(FlatButton):
    def __init__(self, *args):
        super(CheckableFlatButton, self).__init__(*args)
        self.setCheckable(True)

class CheckableButton(QtWidgets.QPushButton):
    def __init__(self, *args):
        super(CheckableButton, self).__init__(*args)
        self.setCheckable(True)

class SaveIconButton(FlatButton):
    def __init__(self):
        super(SaveIconButton, self).__init__()
        self.setIcon(QtGui.QIcon(os.path.join(icons_path, "save.ico")))

class NumberTextField(QtWidgets.QLineEdit):
    def __init__(self, *args, **kwargs):
        super(NumberTextField, self).__init__(*args, **kwargs)
        self.setValidator(QtGui.QDoubleValidator())
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.min = None
        self.max = None

    def text(self):
        return super(NumberTextField, self).text().replace(",", ".")

    def value(self):
        return float(self.text())

    def setValue(self, value):
        if self.min is not None:
            if self.min > value:
                value=self.min
        if self.max is not None:
            if self.max < value:
                value=self.max
        self.setText(str(value))

    def setMinimum(self, Minimum):
        if isinstance(Minimum, float) or isinstance(Minimum ,int):
            self.min=float(Minimum)

    def setMaximum(self, Maximum):
        if isinstance(Maximum, float) or isinstance(Maximum ,int):
            self.max=float(Maximum)


class IntegerTextField(QtWidgets.QLineEdit):
    def __init__(self, *args, **kwargs):
        super(IntegerTextField, self).__init__(*args, **kwargs)
        self.setValidator(QtGui.QIntValidator())
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)


class LabelAlignRight(QtWidgets.QLabel):
    def __init__(self, *args, **kwargs):
        super(LabelAlignRight, self).__init__(*args, **kwargs)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)


class ElidingLabel(QtWidgets.QLabel):
    """QLabel that shrinks long text to fit instead of clipping at the edge.

    A plain QLabel in a narrow grid cell just cuts the text off mid-word with
    no indication there is more, and its size hint fights the layout. This
    keeps the full string (reachable via full_text() and, unless the caller
    sets its own, the tooltip) and paints an elided version sized to the
    current width, re-eliding on resize.

    Elides in the middle by default: for a filename that keeps both the
    leading timestamp and the extension visible, which is what identifies it.

    With setWordWrap(True) nothing is elided — the text flows onto as many
    lines as it needs and stays fully readable. Use that where the value
    must be legible without hovering (a filename); keep eliding where it is
    secondary detail the tooltip can carry.
    """

    def __init__(self, text='', mode=QtCore.Qt.TextElideMode.ElideMiddle,
                 parent=None):
        super(ElidingLabel, self).__init__(text, parent)
        self._full_text = text or ''
        self._elide_mode = mode
        self._auto_tooltip = True
        # Ignored horizontally: take the space the layout offers, never
        # demand more on account of a long path.
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)

    def full_text(self):
        """The unabbreviated text, regardless of what is currently painted."""
        return self._full_text

    def setText(self, text):
        self._full_text = text or ''
        if self._auto_tooltip:
            super(ElidingLabel, self).setToolTip(self._full_text)
        self._apply_elide()

    def setToolTip(self, text):
        # An explicit tooltip wins over the automatic full-text one.
        self._auto_tooltip = not text
        super(ElidingLabel, self).setToolTip(
            text if text else self._full_text)

    def setElideMode(self, mode):
        self._elide_mode = mode
        self._apply_elide()

    def setFixedWidth(self, width):
        # The Ignored policy tells layouts "give me whatever is left", and
        # QWidgetItem then reports a minimum of 0 -- so a pinned width would
        # resize the widget but *not* reserve the space, and the next widget
        # in the row would be placed on top of it. A caller pinning a width
        # means it, so switch to a policy that holds the column open.
        super(ElidingLabel, self).setFixedWidth(width)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed,
                           self.sizePolicy().verticalPolicy())

    def resizeEvent(self, event):
        super(ElidingLabel, self).resizeEvent(event)
        self._apply_elide()

    def setWordWrap(self, on):
        super(ElidingLabel, self).setWordWrap(on)
        if on:
            # Wrapping needs real height-for-width, which the Ignored policy
            # suppresses; and a wrapped label never elides.
            self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                               QtWidgets.QSizePolicy.Policy.Minimum)
        self._apply_elide()

    def _sync_wrapped_height(self):
        """Reserve enough rows for the wrapped text.

        QGridLayout does not resolve height-for-width for items spanning
        columns, so a wrapped label gets a one-line cell and the overflow is
        clipped. Pin the minimum height to what the text actually needs; the
        layout then grows the row. Only written when it changes, so the
        relayout this triggers cannot loop.
        """
        width = self.width()
        if width <= 0:
            return
        needed = self.heightForWidth(width)
        if needed > 0 and self.minimumHeight() != needed:
            self.setMinimumHeight(needed)

    def _apply_elide(self):
        if self.wordWrap():
            super(ElidingLabel, self).setText(self._full_text)
            self._sync_wrapped_height()
            return
        width = max(0, self.width() - self.margin() * 2)
        if width <= 0:
            # Pre-layout: nothing sensible to elide against yet; resizeEvent
            # will re-run this once a real width exists.
            super(ElidingLabel, self).setText(self._full_text)
            return
        elided = self.fontMetrics().elidedText(
            self._full_text, self._elide_mode, width)
        super(ElidingLabel, self).setText(elided)

    def heightForWidth(self, width):
        if self.wordWrap():
            return self.fontMetrics().boundingRect(
                QtCore.QRect(0, 0, width, 0),
                int(self.alignment()) | int(QtCore.Qt.TextFlag.TextWordWrap),
                self._full_text).height()
        return super(ElidingLabel, self).heightForWidth(width)

    def hasHeightForWidth(self):
        return self.wordWrap() or super(ElidingLabel, self).hasHeightForWidth()

    def minimumSizeHint(self):
        if self.wordWrap():
            # Width 0 so a long unbroken path can never widen the panel;
            # the height comes from _sync_wrapped_height's explicit minimum.
            return QtCore.QSize(0, self.minimumHeight())
        return super(ElidingLabel, self).minimumSizeHint()


class ElidedLabel(QtWidgets.QLabel):
    """Single-line label that never widens its window: long text is cut in
    the middle with '…' to fit the available width, and the full text is
    shown as a tooltip."""

    def __init__(self, text='', elide_mode=QtCore.Qt.TextElideMode.ElideMiddle, *args):
        super(ElidedLabel, self).__init__(*args)
        self._full_text = ''
        self._elide_mode = elide_mode
        # Ignored → the layout doesn't use our text width as a minimum.
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text):
        self._full_text = text or ''
        self.setToolTip(self._full_text)
        self._update_elided()

    def text(self):
        return self._full_text

    def resizeEvent(self, event):
        super(ElidedLabel, self).resizeEvent(event)
        self._update_elided()

    def _update_elided(self):
        elided = self.fontMetrics().elidedText(
            self._full_text, self._elide_mode, max(self.width(), 0))
        super(ElidedLabel, self).setText(elided)


class CleanLooksComboBox(QtWidgets.QComboBox):
    cleanlooks = QtWidgets.QStyleFactory.create('motif')

    def __init__(self, *args, **kwargs):
        super(CleanLooksComboBox, self).__init__(*args, **kwargs)
        self.setStyle(CleanLooksComboBox.cleanlooks)


class SpinBoxAlignRight(QtWidgets.QSpinBox):
    def __init__(self, *args, **kwargs):
        super(SpinBoxAlignRight, self).__init__(*args, **kwargs)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)


class DoubleSpinBoxAlignRight(QtWidgets.QDoubleSpinBox):
    def __init__(self, *args, **kwargs):
        super(DoubleSpinBoxAlignRight, self).__init__(*args, **kwargs)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)



class DoubleMultiplySpinBoxAlignRight(QtWidgets.QDoubleSpinBox):
    def __init__(self, *args, **kwargs):
        super(DoubleMultiplySpinBoxAlignRight, self).__init__(*args, **kwargs)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)

    def stepBy(self, p_int):
        self.setValue(self.calc_new_step(self.value(), p_int))

    def calc_new_step(self, value, p_int):
        pow10floor = 10**floor(log10(value))
        if p_int > 0:
            if value / pow10floor < 1.9:
                return pow10floor * 2.0
            elif value / pow10floor < 4.9:
                return pow10floor * 5.0
            else:
                return pow10floor * 10.0
        else:
            if value / pow10floor < 1.1:
                return pow10floor / 2.0
            elif value / pow10floor < 2.1:
                return pow10floor
            elif value / pow10floor < 5.1:
                return pow10floor * 2.0
            else:
                return pow10floor * 5.0


class FlatButton(QtWidgets.QPushButton):
    def __init__(self, *args):
        super(FlatButton, self).__init__(*args)
        pass
        #self.setFlat(True)


class CheckableFlatButton(FlatButton):
    def __init__(self, *args):
        super(CheckableFlatButton, self).__init__(*args)
        self.setCheckable(True)


class RotatedCheckableFlatButton(CheckableFlatButton):
    def __init__(self, *args):
        super(RotatedCheckableFlatButton, self).__init__(*args)

    def paintEvent(self, event):
        painter = QtWidgets.QStylePainter(self)
        painter.rotate(270)
        painter.translate(-1*self.height(), 0)
        painter.drawControl(QtWidgets.QStyle.CE_PushButton, self.getSyleOptions())

    def minimumSizeHint(self):
        size = super(RotatedCheckableFlatButton, self).minimumSizeHint()
        size.transpose()
        return size

    def sizeHint(self):
        size = super(RotatedCheckableFlatButton, self).sizeHint()
        size.transpose()
        return size

    def getSyleOptions(self):
        options = QtWidgets.QStyleOptionButton()
        options.initFrom(self)
        size = options.rect.size()
        size.transpose()
        options.rect.setSize(size)
        if self.isFlat():
            options.features |= QtWidgets.QStyleOptionButton.Flat
        if self.menu():
            options.features |= QtWidgets.QStyleOptionButton.HasMenu
        if self.autoDefault() or self.isDefault():
            options.features |= QtWidgets.QStyleOptionButton.AutoDefaultButton
        if self.isDefault():
            options.features |= QtWidgets.QStyleOptionButton.DefaultButton
        if self.isDown() or (self.menu() and self.menu().isVisible()):
            options.state |= QtWidgets.QStyle.State_Sunken
        if self.isChecked():
            options.state |= QtWidgets.QStyle.State_On
        if not self.isFlat() and not self.isDown():
            options.state |= QtWidgets.QStyle.State_Raised

        options.text = self.text()
        options.icon = self.icon()
        options.iconSize = self.iconSize()
        return options


class HorizontalLine(QtWidgets.QFrame):
    def __init__(self):
        super(HorizontalLine, self).__init__()
        self.setFrameShape(QtWidgets.QFrame.HLine)
        self.setFrameShadow(QtWidgets.QFrame.Sunken)


class VerticalLine(QtWidgets.QFrame):
    def __init__(self):
        super(VerticalLine, self).__init__()
        self.setFrameShape(QtWidgets.QFrame.VLine)
        self.setFrameShadow(QtWidgets.QFrame.Sunken)


class ListTableWidget(QtWidgets.QTableWidget):
    def __init__(self, columns=3):
        super(ListTableWidget, self).__init__()

        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.setColumnCount(columns)
        self.horizontalHeader().setVisible(False)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setStretchLastSection(True)
        self.setShowGrid(False)


class NoRectDelegate(QtWidgets.QItemDelegate):
    def __init__(self):
        super(NoRectDelegate, self).__init__()

    def drawFocus(self, painter, option, rect):
        option.state &= ~QtWidgets.QStyle.State_HasFocus
        QtWidgets.QItemDelegate.drawFocus(self, painter, option, rect)




def HorizontalSpacerItem(minimum_width=0):
    return QtWidgets.QSpacerItem(minimum_width, 0, QtWidgets.QSizePolicy.Policy.MinimumExpanding,
                             QtWidgets.QSizePolicy.Policy.Minimum)

class HorizontalSpacerWidget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self._layout = QtWidgets.QHBoxLayout()
        self._layout.addSpacerItem(HorizontalSpacerItem())
        self.setLayout(self._layout)

def VerticalSpacerItem():
    return QtWidgets.QSpacerItem(0, 0, QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Expanding)
