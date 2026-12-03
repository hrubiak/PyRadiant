# -*- coding: utf8 -*-
# PyRadiant - GUI program for analysis of thermal spectra during
# laser heated diamond anvil cell experiments
# Copyright (C) 2024 Ross Hrubiak (hrubiak@anl.gov)
# High Pressure Collaborative Access Team, Argonne National Laboratory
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

from functools import partial
import os
import numpy as np

from PyQt6 import QtCore, QtWidgets, QtGui
from PyQt6.QtGui import QColor
from PyQt6.QtGui import QIcon
import pyqtgraph as pg
from pyqtgraph.graphicsItems.ROI import Handle
from pyqtgraph import ColorMap, HistogramLUTItem
from .CustomWidgets import (HorizontalSpacerItem, VerticalSpacerItem,
                            DoubleSpinBoxAlignRight, cap_width, FIELD_WIDTH,
                            tinted_group_box_style, ElidingLabel)
#from .HistogramLUTItem import HistogramLUTItem

from .Widgets import StatusBar

from .. import resources_path

'''#pg.setConfigOption('useOpenGL', False)
pg.setConfigOption('leftButtonPan', False)
pg.setConfigOption('background', (20, 20, 20))
#pg.setConfigOption('foreground', 'b')
pg.setConfigOption('antialias', True)'''

colors = {
    'data_pen': '#FFFFFF',
    'data_brush': '#FFFFFF',
    'fit_pen': 'r',
    'downstream': '#FFD700',
    'upstream': '#FF6F61',
    'combined': '#66FFFF'
}


class RoiWidget(QtWidgets.QWidget):
    rois_changed = QtCore.pyqtSignal(list)
    wl_range_changed = QtCore.pyqtSignal(list)
    # Emitted when the user drags a signal ROI on a cal viewer while that
    # side is in cross-mode. Payload: (side, cal-dim signal-ROI limits).
    cal_signal_roi_changed = QtCore.pyqtSignal(str, list)
    # Emitted when the user drags a bg ROI on a cal viewer while that side
    # is in cross-mode. Cal-dim bg is independent of the kinetics-data bg.
    cal_bg_roi_changed = QtCore.pyqtSignal(str, list)
    # Emitted when the user edits a bg ROI on the *main* full-chip panel
    # while the corresponding side is in cross-mode. The full-chip panel
    # BG cells display the cal-dim bg (cross-mode), so edits are routed
    # to cfg.set_cal_dim_bg_roi rather than the data-dim bg setter.
    # Payload: (side, cal-dim [x_min, x_max, y_min, y_max]).
    main_bg_edit = QtCore.pyqtSignal(str, list)

    def __init__(self, roi_num=1, roi_titles=('',), roi_colors=((255, 255, 0)), *args, **kwargs):
        super(RoiWidget, self).__init__(*args, **kwargs)
        # Per-side cross-mode flags. When True for a side, that side's cal
        # 2D viewer uses cal-native axis and shows only its signal ROI at
        # cal-dim coordinates (backgrounds hidden). The signal ROI on that
        # viewer is decoupled from the shared kinetics-dim ROI sync.
        self._ds_cross_mode = False
        self._us_cross_mode = False
        self.roi_num = roi_num
        self.roi_titles = roi_titles
        self.roi_colors = roi_colors

        self._main_vertical_layout = QtWidgets.QVBoxLayout()
        self._main_vertical_layout.setContentsMargins(0, 0, 0, 0)
        self._main_vertical_layout.setSpacing(5)

        self.img_widget = RoiImageWidget(roi_num=roi_num, roi_colors=roi_colors)
        self.ccd_widget = RoiImageWidget(roi_num=0, roi_colors=[])
        # Diagnostic viewer for the kinetics-trend bg subtraction: vstacked
        # per-frame bg-ROI extracts, so the across-strip bg trend and any
        # outliers are visible at a glance. Populated only for kinetics
        # data (>1 frame); tab is hidden otherwise.
        self.bg_stack_widget = RoiImageWidget(roi_num=0, roi_colors=[])
        self.specra_widget = RoiSpectraWidget()

        # Intensity-calibration viewers (2D image + 1D extracted spectrum, per side).
        # 2D viewers carry the same 4 ROIs as the data image so users can drag
        # ROIs while inspecting the calibration; positions sync bidirectionally
        # with the data image ROIs (see _wire_roi_sync).
        # DS Cal image hides indices 1 (us) & 3 (us_bg); US Cal hides 0 (ds) & 2 (ds_bg).
        self.ds_cal_img_widget = RoiImageWidget(roi_num=roi_num, roi_colors=roi_colors)
        self.us_cal_img_widget = RoiImageWidget(roi_num=roi_num, roi_colors=roi_colors)
        self.ds_cal_spec_widget = CalibrationSpecWidget(colors['downstream'])
        self.us_cal_spec_widget = CalibrationSpecWidget(colors['upstream'])

        self.left_tab_widget = QtWidgets.QTabWidget()
        self.left_tab_widget.setTabPosition(QtWidgets.QTabWidget.TabPosition.West)
        self.left_tab_widget.setCurrentIndex(0)
        self.left_tab_widget.addTab(self.specra_widget, '1D')
        self.left_tab_widget.addTab(self.img_widget, '2D')
        self.left_tab_widget.addTab(self.ccd_widget, 'RAW')
        self._bg_stack_tab_ind = self.left_tab_widget.addTab(self.bg_stack_widget, 'BG Trend')
        # Cal tabs — grouped per side, 1D then 2D to match the existing data
        # tab order above (1D, 2D, RAW).
        self._ds_cal_spec_tab_ind = self.left_tab_widget.addTab(self.ds_cal_spec_widget, 'DS Cal 1D')
        self._ds_cal_img_tab_ind = self.left_tab_widget.addTab(self.ds_cal_img_widget, 'DS Cal 2D')
        self._us_cal_spec_tab_ind = self.left_tab_widget.addTab(self.us_cal_spec_widget, 'US Cal 1D')
        self._us_cal_img_tab_ind = self.left_tab_widget.addTab(self.us_cal_img_widget, 'US Cal 2D')


        self.wl_range_widget = wavelengthRangeGB()
        
        self.status_bar = self.img_widget.status_bar

        # Kinetics-projection state. When kinetics data is loaded, the
        # main ROI panel displays full-chip Y (signal = window_y + strip;
        # bg = cal-dim if a full-chip cal is present, else disabled).
        # A parallel read-only "ROI (kinetics strip)" panel shows the
        # underlying strip-Y that the extractor actually uses.
        self._kinetics_active = False
        self._kinetics_window_y = 0
        self._kinetics_window_height = 0
        self._cross_mode_bg = {'ds': None, 'us': None}

        self.roi_gb = QtWidgets.QGroupBox('ROI (full-chip)')
        self._roi_v_bs_layout = QtWidgets.QVBoxLayout(self.roi_gb)
        self._roi_v_bs_layout.setSpacing(2)
        self._roi_v_bs_layout.setContentsMargins(6, 4, 6, 4)
        self._roi_v_bs_layout.addWidget(roi_table_header())
        self.roi_gbs = []
        self.create_roi_gbs()

        # Kinetics-strip ROI panel. Hidden by default; shown (and the
        # full-chip panel hidden) only when kinetics-interleaved data is
        # loaded. Values are strip-Y (== data-viewer coords) and edits
        # route through _update_img_roi_from_kin.
        self.roi_kin_gb = QtWidgets.QGroupBox('ROI (kinetics strip)')
        self._roi_kin_v_layout = QtWidgets.QVBoxLayout(self.roi_kin_gb)
        self._roi_kin_v_layout.setSpacing(2)
        self._roi_kin_v_layout.setContentsMargins(6, 4, 6, 4)
        self._roi_kin_v_layout.addWidget(roi_table_header())
        self.roi_kin_gbs = [None] * self.roi_num
        for ind in ROI_ROW_ORDER[:self.roi_num]:
            kgb = RoiGroupBox(self.roi_titles[ind], self.roi_colors[ind])
            kgb.roi_txt_changed.connect(
                partial(self._update_img_roi_from_kin, ind))
            self.roi_kin_gbs[ind] = kgb
            self._roi_kin_v_layout.addWidget(kgb)
        self.roi_kin_gb.setVisible(False)
        # (Old bg-mode checkboxes removed — replaced by BackgroundSubtractionGB
        # in TemperatureWidget's settings panel.)

        self._main_vertical_layout.addWidget(self.left_tab_widget)
        #self._main_vertical_layout.addWidget(self.roi_gb)
        #self._main_vertical_layout.addWidget(self.status_bar)

        self.pos_lbl = self.status_bar.left_lbl

        
       
        self.setLayout(self._main_vertical_layout)

        self.create_signals()
        
      

    def create_roi_gbs(self):
        """Build the ROI rows.

        `roi_gbs` stays indexed by ROI number (0=DS, 1=US, 2=bg DS, 3=bg US)
        because every caller indexes it that way; only the order the rows
        are added to the layout follows ROI_ROW_ORDER.
        """
        self.roi_gbs = [None] * self.roi_num
        for ind in ROI_ROW_ORDER[:self.roi_num]:
            gb = RoiGroupBox(self.roi_titles[ind], self.roi_colors[ind])
            gb.roi_txt_changed.connect(partial(self._update_img_roi, ind))
            self.roi_gbs[ind] = gb
            self._roi_v_bs_layout.addWidget(gb)

    def create_signals(self):
        self.img_widget.rois_changed.connect(self._update_roi_gbs)
        self.wl_range_widget.wl_start.editingFinished.connect(self.wl_range_widget_editingFinished_callback)
        self.wl_range_widget.wl_end.editingFinished.connect(self.wl_range_widget_editingFinished_callback)

        # Cal-image ROIs: hide the ones not relevant to each side, and mirror
        # positions bidirectionally with the data image ROIs so a drag on any
        # of the three viewers updates the other two.
        # DS cal: hide us(1) and us_bg(3). US cal: hide ds(0) and ds_bg(2).
        if len(self.ds_cal_img_widget.rois) >= 4:
            self.ds_cal_img_widget.rois[1].setVisible(False)
            self.ds_cal_img_widget.rois[3].setVisible(False)
        if len(self.us_cal_img_widget.rois) >= 4:
            self.us_cal_img_widget.rois[0].setVisible(False)
            self.us_cal_img_widget.rois[2].setVisible(False)
        self._wire_roi_sync()

    def _wire_roi_sync(self):
        """Mirror ROI positions across data + ds_cal + us_cal 2D viewers.

        When a ROI at index i moves on any viewer, copy its (pos, size) to the
        same-index ROI on the other viewers. A re-entry flag prevents the
        obvious infinite ping-pong; we don't block signals on the receivers so
        that each viewer's own roi_changed handler still runs (which does the
        within-image x-coord synchronization the app relies on).
        """
        self._roi_sync_in_progress = False
        viewers = [self.img_widget, self.ds_cal_img_widget, self.us_cal_img_widget]
        n = min(len(v.rois) for v in viewers)
        for i in range(n):
            for src in viewers:
                src.rois[i].sigRegionChanged.connect(
                    partial(self._mirror_roi, viewers, i))

    def _mirror_roi(self, viewers, index, source_roi):
        if self._roi_sync_in_progress:
            return
        self._roi_sync_in_progress = True
        try:
            # In cross-mode, the affected cal viewer's signal ROI lives in
            # cal-dim coords while the data viewer's ROI is in kinetics-dim
            # coords — a raw copy would smear one coordinate system onto the
            # other. Skip signal-ROI mirroring for the affected side; the
            # model layer's sync helpers keep the underlying ROIs consistent
            # and the controller re-plots after any resulting change.
            def is_side_index(idx, side):
                # Signal + bg indices belonging to this side (0/2 for ds, 1/3 for us).
                if side == 'ds':
                    return idx in (0, 2)
                return idx in (1, 3)

            def skip_target(target_viewer, idx):
                if (self._ds_cross_mode and target_viewer is self.ds_cal_img_widget
                        and is_side_index(idx, 'ds')):
                    return True
                if (self._us_cross_mode and target_viewer is self.us_cal_img_widget
                        and is_side_index(idx, 'us')):
                    return True
                return False

            def skip_source(src_viewer, idx):
                if (self._ds_cross_mode and src_viewer is self.ds_cal_img_widget
                        and is_side_index(idx, 'ds')):
                    return True
                if (self._us_cross_mode and src_viewer is self.us_cal_img_widget
                        and is_side_index(idx, 'us')):
                    return True
                return False

            source_viewer = None
            for v in viewers:
                if v.rois[index] is source_roi:
                    source_viewer = v
                    break

            if source_viewer is not None and skip_source(source_viewer, index):
                # Cal-viewer drag in cross-mode: don't mirror; route to the
                # dedicated signal- or bg-specific signal so the model
                # updates the cal-dim ROI only (kinetics-dim untouched for
                # bg; re-derived from cal-dim for signal).
                side = 'ds' if source_viewer is self.ds_cal_img_widget else 'us'
                limits = source_viewer.get_roi_limits()[index]
                if index in (0, 1):
                    self.cal_signal_roi_changed.emit(side, limits)
                else:
                    self.cal_bg_roi_changed.emit(side, limits)
                return

            pos = source_roi.pos()
            size = source_roi.size()
            for v in viewers:
                target = v.rois[index]
                if target is source_roi:
                    continue
                if skip_target(v, index):
                    continue
                target.setPos(pos)
                target.setSize(size)
        finally:
            self._roi_sync_in_progress = False

    def set_cross_mode_cal(self, side, cal_shape, signal_roi_limits,
                           wavelength_rect, bg_roi_limits=None):
        """Enable cross-mode display for a cal viewer.

        `wavelength_rect` is (x, 0, w, cal_h) so the cal image occupies its
        native pixel-row range on the y axis. `signal_roi_limits` is the
        cal-dim [x_min, x_max, y_min, y_max] for the side's signal ROI.
        `bg_roi_limits`, if given, positions the side's bg ROI at cal-dim
        (idx 2 for DS, idx 3 for US). The other side's ROIs stay hidden.
        """
        assert side in ('ds', 'us')
        cal_widget = self.ds_cal_img_widget if side == 'ds' else self.us_cal_img_widget
        signal_idx = 0 if side == 'ds' else 1
        bg_idx = 2 if side == 'ds' else 3
        if side == 'ds':
            self._ds_cross_mode = True
        else:
            self._us_cross_mode = True
        # Cal-native geometry
        cal_widget.set_wavelength_calibration(wavelength_rect)
        # Hide the other-side ROIs; keep this side's bg visible if we have
        # cal-dim limits for it. Without limits (defensive path), hide bg
        # rather than leaving it at stale kinetics-dim coords.
        if len(cal_widget.rois) >= 4:
            if side == 'ds':
                cal_widget.rois[1].setVisible(False)
                cal_widget.rois[3].setVisible(False)
                cal_widget.rois[bg_idx].setVisible(bg_roi_limits is not None)
            else:
                cal_widget.rois[0].setVisible(False)
                cal_widget.rois[2].setVisible(False)
                cal_widget.rois[bg_idx].setVisible(bg_roi_limits is not None)
        # Position ROIs at cal-dim coords, bypassing shared sync
        self._roi_sync_in_progress = True
        try:
            cal_widget.blockSignals(True)
            cal_widget.update_roi(signal_idx, signal_roi_limits)
            if bg_roi_limits is not None:
                cal_widget.update_roi(bg_idx, bg_roi_limits)
            cal_widget.blockSignals(False)
        finally:
            self._roi_sync_in_progress = False

    def clear_cross_mode_cal(self, side, shared_rect=None,
                             shared_signal_roi=None,
                             shared_bg_roi=None):
        """Disable cross-mode for a cal viewer; restore shared visibility
        (DS Cal shows idx 0, 2; US Cal shows idx 1, 3). Optionally apply
        the shared wavelength rect and the shared (data-dim) signal + bg
        ROI positions so the cal viewer matches the data viewer immediately —
        needed when transitioning back from cross-mode without going
        through the full data_changed_signal_callback pipeline."""
        if side == 'ds':
            self._ds_cross_mode = False
            cal_widget = self.ds_cal_img_widget
            signal_idx = 0
            bg_idx = 2
            visibility = (True, False, True, False)
        else:
            self._us_cross_mode = False
            cal_widget = self.us_cal_img_widget
            signal_idx = 1
            bg_idx = 3
            visibility = (False, True, False, True)
        if len(cal_widget.rois) >= 4:
            for i, vis in enumerate(visibility):
                cal_widget.rois[i].setVisible(vis)
        if shared_rect is not None:
            cal_widget.set_wavelength_calibration(shared_rect)
        if shared_signal_roi is not None or shared_bg_roi is not None:
            self._roi_sync_in_progress = True
            try:
                cal_widget.blockSignals(True)
                if shared_signal_roi is not None:
                    cal_widget.update_roi(signal_idx, shared_signal_roi)
                if shared_bg_roi is not None:
                    cal_widget.update_roi(bg_idx, shared_bg_roi)
                cal_widget.blockSignals(False)
            finally:
                self._roi_sync_in_progress = False

    def wl_range_widget_editingFinished_callback(self):
        wl_range = [int(round(float(str(self.wl_range_widget.wl_start.text())))),int(round(float(str(self.wl_range_widget.wl_end.text()))))]
        self.wl_range_changed.emit(wl_range)
    
    def set_wl_range(self, wl_range):
        self.wl_range_widget.blockSignals(True)
        self.wl_range_widget.wl_start.setText(str(wl_range[0]))
        self.wl_range_widget.wl_end.setText(str(wl_range[1]))
        self.wl_range_widget.blockSignals(False)

    def _side_for_index(self, ind):
        # 0/2 → 'ds'; 1/3 → 'us'
        return 'ds' if ind in (0, 2) else 'us'

    def _to_fullchip(self, ind, strip_limits):
        """Project a strip-Y limits list → full-chip Y for the main panel.

        Signal (0/1): y += window_y.
        BG (2/3) in cross-mode: return the stored cal-dim bg limits.
        BG (2/3) otherwise: return None → main-panel BG cells are disabled.
        Full-chip data (kinetics inactive): pass through unchanged.
        """
        if not self._kinetics_active:
            return list(strip_limits)
        x_min, x_max, y_min, y_max = strip_limits
        if ind in (0, 1):
            wy = int(self._kinetics_window_y)
            return [int(x_min), int(x_max),
                    int(y_min) + wy, int(y_max) + wy]
        side = self._side_for_index(ind)
        cal_bg = self._cross_mode_bg.get(side)
        if cal_bg is None:
            return None
        return [int(v) for v in cal_bg]

    def _to_strip(self, ind, fullchip_limits):
        """Reverse of _to_fullchip for a user edit typed into the main panel.

        Signal (0/1): y -= window_y, clamp to [0, window_height-1].
        BG (2/3) in cross-mode: return the raw fullchip limits (setter is
            cfg.set_cal_dim_bg_roi via main_bg_edit — not routed to
            data-dim viewers).
        BG (2/3) otherwise: None (spinboxes are disabled).
        Full-chip data (kinetics inactive): pass through unchanged.
        """
        if not self._kinetics_active:
            return list(fullchip_limits)
        x_min, x_max, y_min, y_max = fullchip_limits
        if ind in (0, 1):
            wy = int(self._kinetics_window_y)
            wh = int(self._kinetics_window_height)
            y0 = int(y_min) - wy
            y1 = int(y_max) - wy
            if wh > 0:
                y0 = max(0, min(wh - 1, y0))
                y1 = max(0, min(wh - 1, y1))
            return [int(x_min), int(x_max), y0, y1]
        side = self._side_for_index(ind)
        if self._cross_mode_bg.get(side) is None:
            return None
        return [int(v) for v in fullchip_limits]

    def update_kinetics_roi_gbs(self, rois_list_strip):
        """Write strip-Y limits into the kinetics-strip panel. Signals are
        blocked during the write so the panel's own roi_txt_changed does
        not re-fire _update_img_roi_from_kin."""
        for ind, kgb in enumerate(self.roi_kin_gbs):
            if ind >= len(rois_list_strip):
                continue
            kgb.blockSignals(True)
            kgb.update_roi_txt(rois_list_strip[ind])
            kgb.blockSignals(False)

    def set_kinetics_context(self, active, window_y, window_height,
                             ds_cross_bg, us_cross_bg):
        """Set the kinetics-projection context for the ROI panels.

        active: True only for `kinetics_mode == 'kinetics-interleaved'`
            (interleaved kinetics needs the strip↔full-chip projection).
            For non-interleaved 'kinetics' the controller passes False
            here: the strip panel stays hidden and the main panel shows
            raw frame Y (which equals physical chip row when window_y=0).
            Toggles visibility of the read-only kinetics-strip panel;
            switches main-panel signal display from strip-Y to full-chip Y.
        window_y, window_height: kinetics_info fields; used for the
            strip ↔ full-chip projection.
        ds_cross_bg, us_cross_bg: cal-dim bg limits when the side is in
            cross-mode (else None). Drives main-panel BG editability.
        """
        self._kinetics_active = bool(active)
        self._kinetics_window_y = int(window_y or 0)
        self._kinetics_window_height = int(window_height or 0)
        self._cross_mode_bg['ds'] = (
            list(ds_cross_bg) if ds_cross_bg is not None else None)
        self._cross_mode_bg['us'] = (
            list(us_cross_bg) if us_cross_bg is not None else None)
        # Show exactly one of the two ROI panels: kinetics-strip when
        # kinetics is active (interleaved), full-chip otherwise.
        self.roi_kin_gb.setVisible(self._kinetics_active)
        self.roi_gb.setVisible(not self._kinetics_active)
        # Refresh main-panel BG editability + re-project current strip
        # limits into full-chip display.
        strip_rois = self.img_widget.get_roi_limits()
        self._refresh_main_panel_from_strip(strip_rois)
        if self._kinetics_active:
            self.update_kinetics_roi_gbs(strip_rois)

    def _refresh_main_panel_from_strip(self, rois_list_strip):
        """Update main full-chip panel from raw strip-Y limits. Applies
        the strip → full-chip projection and toggles BG editability."""
        for ind, roi_gb in enumerate(self.roi_gbs):
            if ind >= len(rois_list_strip):
                continue
            fc = self._to_fullchip(ind, rois_list_strip[ind])
            if fc is None:
                # BG kinetics, no cross-mode cal: no valid full-chip BG.
                roi_gb.set_y_editable(False)
                # Keep X in sync with signal X range (already handled
                # by _update_img_roi callers).
                continue
            roi_gb.set_y_editable(True)
            roi_gb.blockSignals(True)
            roi_gb.update_roi_txt(fc)
            roi_gb.blockSignals(False)

    def _update_roi_gbs(self, rois_list):
        # rois_list is in the img_widget's coordinate system — strip-Y
        # when kinetics data is loaded, full-chip Y otherwise.
        self._refresh_main_panel_from_strip(rois_list)
        if self._kinetics_active:
            self.update_kinetics_roi_gbs(rois_list)
        roi_limits = self.img_widget.get_roi_limits()
        self.rois_changed.emit(roi_limits)

    def _update_img_roi(self, ind, roi_list):
        # roi_list holds what the user just typed into roi_gbs[ind] —
        # full-chip Y when kinetics_active, else strip-Y (== data-dim).
        side = self._side_for_index(ind)
        # Cross-mode BG edit in the main panel: route to the cal-dim
        # setter; do NOT touch data-dim bg. The controller re-runs the
        # cal viewer refresh; strip panel bg is unchanged.
        if (self._kinetics_active and ind in (2, 3)
                and self._cross_mode_bg.get(side) is not None):
            self._cross_mode_bg[side] = [int(v) for v in roi_list]
            # Refresh the main-panel display so N (y count) updates too.
            n = int(round(abs(int(roi_list[3]) - int(roi_list[2]))))
            self.roi_gbs[ind].y_n_txt.setText(str(n))
            # Keep X in sync across all main-panel gbs.
            for gb in self.roi_gbs:
                gb.blockSignals(True)
                gb.x_min_txt.setValue(int(roi_list[0]))
                gb.x_max_txt.setValue(int(roi_list[1]))
                gb.blockSignals(False)
            self.main_bg_edit.emit(side, [int(v) for v in roi_list])
            return

        # Convert user-typed limits → strip-Y limits for the viewers.
        strip_limits = self._to_strip(ind, roi_list)
        if strip_limits is None:
            # BG cell disabled and no cross-mode target — nothing to do.
            return

        gb_y_start = int(strip_limits[2])
        gb_y_end = int(strip_limits[3])
        n = int(round(abs(gb_y_end - gb_y_start)))
        self.roi_gbs[ind].y_n_txt.setText(str(n))
        # Keep the main-panel X range synced across all four groupboxes.
        for gb in self.roi_gbs:
            x_start = roi_list[0]
            x_end = roi_list[1]
            gb.blockSignals(True)
            gb.x_min_txt.setValue(int(x_start))
            gb.x_max_txt.setValue(int(x_end))
            gb.blockSignals(False)

        # Update the data image and both cal images in lockstep. Each viewer's
        # update_roi blocks its own sigRegionChanged, so the sigRegionChanged-
        # driven mirror in _wire_roi_sync is bypassed here — we mirror
        # explicitly instead so the cal-image ROIs stay in sync after .trs
        # restore / set_rois calls (which never fire sigRegionChanged).
        # In cross-mode, a cal viewer's signal ROI lives in cal-dim coords
        # and is set separately via set_cross_mode_cal — skip it here so
        # kinetics-dim coords don't clobber the cal-dim display.
        for w in (self.img_widget, self.ds_cal_img_widget, self.us_cal_img_widget):
            if w is self.ds_cal_img_widget and self._ds_cross_mode and ind in (0, 2):
                continue
            if w is self.us_cal_img_widget and self._us_cross_mode and ind in (1, 3):
                continue
            w.blockSignals(True)
            w.update_roi(ind, strip_limits)
            w.blockSignals(False)
        roi_limits = self.img_widget.get_roi_limits()
        # Mirror strip-Y into the kinetics-strip panel too.
        if self._kinetics_active:
            self.update_kinetics_roi_gbs(roi_limits)
        self.rois_changed.emit(roi_limits)

    def _update_img_roi_from_kin(self, ind, roi_list):
        """User edited a spinbox in the kinetics-strip (read-write) panel.

        roi_list is already in strip-Y (== data-viewer coords), so no
        strip→fullchip projection is applied. Signal (0/1) Y is clamped
        to [0, window_height-1]. BG (2/3) edits target the data-dim BG
        directly here — the cross-mode cal-dim BG (which the full-chip
        panel routes via `main_bg_edit`) is separate and unaffected.
        """
        if not self._kinetics_active:
            return
        x_min = int(roi_list[0])
        x_max = int(roi_list[1])
        y_min = int(roi_list[2])
        y_max = int(roi_list[3])
        wh = int(self._kinetics_window_height)
        if wh > 0:
            y_min = max(0, min(wh - 1, y_min))
            y_max = max(0, min(wh, y_max))
        strip_limits = [x_min, x_max, y_min, y_max]

        n = int(round(abs(strip_limits[3] - strip_limits[2])))
        self.roi_kin_gbs[ind].blockSignals(True)
        self.roi_kin_gbs[ind].y_n_txt.setText(str(n))
        self.roi_kin_gbs[ind].blockSignals(False)

        # X range is shared across all ROIs (single wavelength window):
        # mirror to every groupbox in both panels.
        for gb in list(self.roi_gbs) + list(self.roi_kin_gbs):
            gb.blockSignals(True)
            gb.x_min_txt.setValue(x_min)
            gb.x_max_txt.setValue(x_max)
            gb.blockSignals(False)

        # Push into the 2D viewers (skip cal viewers in cross-mode to
        # avoid clobbering their cal-dim coords).
        for w in (self.img_widget, self.ds_cal_img_widget, self.us_cal_img_widget):
            if w is self.ds_cal_img_widget and self._ds_cross_mode and ind in (0, 2):
                continue
            if w is self.us_cal_img_widget and self._us_cross_mode and ind in (1, 3):
                continue
            w.blockSignals(True)
            w.update_roi(ind, strip_limits)
            w.blockSignals(False)

        roi_limits = self.img_widget.get_roi_limits()
        # Reproject strip → full-chip so the (hidden) main panel stays
        # consistent if the user toggles back out of kinetics.
        self._refresh_main_panel_from_strip(roi_limits)
        self.rois_changed.emit(roi_limits)

    def set_rois(self, rois_list):
        """Push data-dim (strip-Y for kinetics) ROIs into the three 2D
        viewers and refresh the display panels.

        Bypasses `_update_img_roi` on purpose: that path handles USER
        typing into the full-chip panel (including a cross-mode BG
        branch that early-returns to route the edit to a cal-dim setter
        via `main_bg_edit`). Programmatic pushes from the controller
        must not enter that branch — the BG would never reach the data
        viewer and `_cross_mode_bg` state would be clobbered with
        data-dim coords."""
        self.blockSignals(True)
        self.roi_gb.blockSignals(True)
        try:
            for ind in range(self.roi_num):
                if ind >= len(rois_list):
                    continue
                limits = list(rois_list[ind])
                for w in (self.img_widget, self.ds_cal_img_widget,
                          self.us_cal_img_widget):
                    # Skip cal viewers in cross-mode; cal-dim coords are
                    # applied separately by set_cross_mode_cal.
                    if (w is self.ds_cal_img_widget
                            and self._ds_cross_mode and ind in (0, 2)):
                        continue
                    if (w is self.us_cal_img_widget
                            and self._us_cross_mode and ind in (1, 3)):
                        continue
                    w.blockSignals(True)
                    w.update_roi(ind, limits)
                    w.blockSignals(False)
            self._update_roi_gbs(rois_list)
        finally:
            self.blockSignals(False)
            self.roi_gb.blockSignals(False)

    def get_rois(self):
        return self.img_widget.get_roi_limits()

    def plot_img(self, img_data):
        if img_data is not None:
            self.img_widget.plot_image(img_data.T)

    def plot_raw_ccd(self, ccd_data):
        if ccd_data is not None:
            self.ccd_widget.plot_image(ccd_data.T)

    def plot_bg_stack(self, bg_stack_data):
        """Show the per-frame bg-ROI extracts stacked vertically. Passing
        None hides the tab (non-kinetics / no bg-ROI). Otherwise the tab
        is made visible and the image is drawn."""
        if bg_stack_data is None:
            self.left_tab_widget.setTabVisible(self._bg_stack_tab_ind, False)
            return
        self.left_tab_widget.setTabVisible(self._bg_stack_tab_ind, True)
        self.bg_stack_widget.plot_image(bg_stack_data.T)

    def plot_ds_calibration_image(self, img_data):
        if img_data is not None:
            self.ds_cal_img_widget.plot_image(img_data.T)

    def plot_us_calibration_image(self, img_data):
        if img_data is not None:
            self.us_cal_img_widget.plot_image(img_data.T)

    def plot_ds_calibration_spectrum(self, x, y):
        self.ds_cal_spec_widget.plot_data(x, y)

    def plot_us_calibration_spectrum(self, x, y):
        self.us_cal_spec_widget.plot_data(x, y)

    def add_item(self, pg_item):
        self.img_widget.pg_viewbox.addItem(pg_item)

    def set_mode(self, mode):
        """Hide the us ROI (index 1) and us_bg ROI (index 3) in single-sided mode:
        the ROI overlays on the 2D image, the us spectrum panel, the us/us_bg
        parameter group boxes in the 'ROI' section, and the US Cal tabs."""
        self.img_widget.set_mode(mode)
        self.specra_widget.set_mode(mode)
        # ROI parameter group boxes: laid out (0,0)=ds, (1,0)=us, (0,1)=ds_bg, (1,1)=us_bg.
        # Hide the us row (indices 1 and 3).
        dual = mode == 'dual'
        if len(self.roi_gbs) >= 4:
            self.roi_gbs[1].setVisible(dual)
            self.roi_gbs[3].setVisible(dual)
        # Hide US Cal tabs when only one side is meaningful.
        self.left_tab_widget.setTabVisible(self._us_cal_img_tab_ind, dual)
        self.left_tab_widget.setTabVisible(self._us_cal_spec_tab_ind, dual)


class wavelengthRangeGB(QtWidgets.QGroupBox):
    def __init__(self, *args, **kwargs):
        super().__init__('Wavelength range (nm)')
        
        self._layout = QtWidgets.QGridLayout(self)

        start_lbl = QtWidgets.QLabel("Start:")
        

        self._layout.addWidget(start_lbl,0,0)
        self.wl_start = IntegerTextField('0')
        self._layout.addWidget(self.wl_start,0,1)
        self._layout.addWidget(QtWidgets.QLabel("End:"),0,2)
        self.wl_end= IntegerTextField('0')
        self._layout.addWidget(self.wl_end,0,3)
        

# --- ROI table geometry -----------------------------------------------------
#
# The four ROIs used to be four framed group boxes in a 2x2 grid: 280 px wide
# and nine rows tall, in a sidebar that only has ~264 px to give. They are now
# one row each in a single table. Fixed column widths (rather than a shared
# QGridLayout) keep the columns aligned while letting a whole row be hidden
# with setVisible(), which single-sided mode relies on.
ROI_SWATCH_W = 10
ROI_FIELD_W = 58
ROI_COUNT_W = 32
#: Row names the column has to be able to show in full.
ROI_ROW_NAMES = ('Downstream', 'Upstream', 'Bg (DS)', 'Bg (US)')


def roi_label_width():
    """Width of the ROI name column, measured rather than guessed.

    A hard-coded number is wrong as soon as the theme or the UI font size
    changes -- 74 px fitted 'Downstream' in the test harness's 9 pt font and
    elided it to 'Downstre...' under the app's actual theme. Ask the font.
    """
    metrics = QtGui.QFontMetrics(QtWidgets.QApplication.font())
    return max(metrics.horizontalAdvance(name)
               for name in ROI_ROW_NAMES) + 8


def roi_name_column_width():
    """Swatch + gap + name, i.e. the whole first column."""
    return ROI_SWATCH_W + 3 + roi_label_width()
#: Display order of the rows, by ROI index (0=DS, 1=US, 2=bg DS, 3=bg US):
#: each signal ROI followed by its own background.
ROI_ROW_ORDER = (0, 2, 1, 3)


def roi_table_header():
    """Column headings sized to match the rows below them."""
    header = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(header)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(3)
    spacer = QtWidgets.QLabel('')
    spacer.setFixedWidth(roi_name_column_width())
    layout.addWidget(spacer)
    for text, width in (('Start', ROI_FIELD_W), ('End', ROI_FIELD_W),
                        ('n', ROI_COUNT_W)):
        lbl = QtWidgets.QLabel(text)
        lbl.setFixedWidth(width)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight
                         | QtCore.Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(lbl)
    layout.addStretch(1)
    return header


class RoiGroupBox(QtWidgets.QWidget):
    """One ROI as a single table row: name, Start, End, n.

    Despite the name -- kept so the rest of this module and its many
    ``roi_gbs[i].y_min_txt`` call sites are untouched -- this is no longer a
    group box. The ROI's colour, which used to be the box frame, is now the
    row label's text colour.
    """
    roi_txt_changed = QtCore.pyqtSignal(list)

    def __init__(self, title, color):
        super(RoiGroupBox, self).__init__()
        self.color = color
        self._layout = QtWidgets.QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(3)

        # X limits are not shown -- they are whole-width for every ROI --
        # but they are still the value store get_roi_limits() reads from.
        self.x_min_txt = IntegerSpinBox()
        self.x_max_txt = IntegerSpinBox()
        self.y_min_txt = IntegerSpinBox()
        self.y_max_txt = IntegerSpinBox()
        # Read-only derived count: a label, not a field, so it does not look
        # editable and does not cost a field's width.
        self.y_n_txt = QtWidgets.QLabel('')
        self.y_n_txt.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight
                                  | QtCore.Qt.AlignmentFlag.AlignVCenter)

        # The ROI colour used to be the box frame. As coloured label text it
        # is hard to read against a light background, so it becomes a swatch
        # and the name stays in the normal text colour -- legible whatever
        # the system theme is, and it still matches the overlay on the image.
        self.color_swatch = QtWidgets.QLabel()
        self.color_swatch.setFixedSize(ROI_SWATCH_W, ROI_SWATCH_W)
        self.color_swatch.setStyleSheet(
            'background-color: rgb{0}; border-radius: 2px;'.format(self.color))

        self.title_lbl = ElidingLabel(
            title, mode=QtCore.Qt.TextElideMode.ElideRight)
        self.title_lbl.setToolTip(title)

        self._layout.addWidget(self.color_swatch)
        for widget, width in ((self.title_lbl, roi_label_width()),
                              (self.y_min_txt, ROI_FIELD_W),
                              (self.y_max_txt, ROI_FIELD_W),
                              (self.y_n_txt, ROI_COUNT_W)):
            widget.setFixedWidth(width)
            self._layout.addWidget(widget)
        self._layout.addStretch(1)

        self.create_signals()

    def create_signals(self):
        self.x_min_txt.valueChanged.connect(partial(self._roi_txt_changed, self.x_min_txt))
        self.x_max_txt.valueChanged.connect(partial(self._roi_txt_changed, self.x_max_txt))
        self.y_min_txt.valueChanged.connect(partial(self._roi_txt_changed, self.y_min_txt))
        self.y_max_txt.valueChanged.connect(partial(self._roi_txt_changed, self.y_max_txt))

    def get_roi_limits(self):
        x_min = int(self.x_min_txt.value())
        x_max = int(self.x_max_txt.value())
        y_min = int(self.y_min_txt.value())
        y_max = int(self.y_max_txt.value())

        return [x_min, x_max, y_min, y_max]

    def update_roi_txt(self, roi_list):
        self.blockSignals(True)
        self.x_min_txt.setValue(int(np.round(roi_list[0])))
        self.x_max_txt.setValue(int(np.round(roi_list[1])))
        self.y_min_txt.setValue(int(np.round(roi_list[2])))
        self.y_max_txt.setValue(int(np.round(roi_list[3])))
        self.y_n_txt.setText(str(int(abs(np.round(roi_list[3])-np.round(roi_list[2])))))
        self.blockSignals(False)

    def _roi_txt_changed(self, txt_box):
        self.roi_txt_changed.emit(self.get_roi_limits())

    def set_y_editable(self, enabled):
        """Enable/disable the Y spinboxes (X stays editable — X coord is
        always meaningful across kinetics-strip and full-chip)."""
        self.y_min_txt.setEnabled(bool(enabled))
        self.y_max_txt.setEnabled(bool(enabled))
        self.y_n_txt.setEnabled(bool(enabled))
        if not enabled:
            # Communicate "no valid full-chip Y" visually.
            self.y_min_txt.setSpecialValueText('')
            self.y_max_txt.setSpecialValueText('')
            self.y_n_txt.setText('N/A')


class CalRoiPanel(QtWidgets.QGroupBox):
    """Numeric readout of the ROIs used to extract signal + background
    from the *calibration* image. 2x2 layout mirrors the data ROI panel
    (0=DS sig, 1=US sig, 2=DS bg, 3=US bg). Editable only when the side
    is in cross-mode (cal dim differs from data dim). Read-only in
    same-dim mode (cal shares the data ROIs). Cells for sides whose cal
    file is not loaded are greyed out."""

    signal_edited = QtCore.pyqtSignal(str, list)  # (side, [x0,x1,y0,y1])
    bg_edited = QtCore.pyqtSignal(str, list)

    # Short labels: the panel title already says these are the cal ROIs.
    _TITLES = ('Downstream', 'Upstream', 'Bg (DS)', 'Bg (US)')
    _COLORS = ((255, 215, 0), (255, 111, 97),
               (151, 135, 50), (157, 60, 50))
    _SIDES = ('ds', 'us', 'ds', 'us')

    def __init__(self, *args, **kwargs):
        super().__init__('Cal ROIs')
        self._layout = QtWidgets.QVBoxLayout(self)
        self._layout.setSpacing(2)
        # Tight margins: this panel is a group box nested inside the
        # Intensity calibration group box, so its padding is charged twice.
        self._layout.setContentsMargins(2, 4, 2, 4)
        self._layout.addWidget(roi_table_header())
        self.gbs = [None] * 4
        for ind in ROI_ROW_ORDER:
            gb = RoiGroupBox(self._TITLES[ind], self._COLORS[ind])
            self._layout.addWidget(gb)
            self.gbs[ind] = gb
            side = self._SIDES[ind]
            gb.roi_txt_changed.connect(
                partial(self._on_edit, ind, side, is_bg=ind in (2, 3)))
        # Per-cell editable flag; guards signal emission when we're only
        # displaying (non-cross-mode or absent cal).
        self._editable = [False] * 4
        self.setVisible(False)

    def _on_edit(self, ind, side, limits, is_bg=False):
        if not self._editable[ind]:
            return
        if is_bg:
            self.bg_edited.emit(side, [int(v) for v in limits])
        else:
            self.signal_edited.emit(side, [int(v) for v in limits])

    def _write_cell(self, ind, limits, editable):
        gb = self.gbs[ind]
        gb.blockSignals(True)
        try:
            if limits is None:
                gb.x_min_txt.setValue(0)
                gb.x_max_txt.setValue(0)
                gb.y_min_txt.setValue(0)
                gb.y_max_txt.setValue(0)
                gb.y_n_txt.setText('—')
            else:
                gb.update_roi_txt(limits)
            for w in (gb.x_min_txt, gb.x_max_txt,
                      gb.y_min_txt, gb.y_max_txt):
                w.setReadOnly(not editable)
                w.setEnabled(limits is not None)
            gb.y_n_txt.setEnabled(limits is not None)
        finally:
            gb.blockSignals(False)
        self._editable[ind] = bool(editable) and limits is not None

    def apply_state(self, ds_cross, us_cross,
                    ds_data_limits, us_data_limits,
                    ds_present, us_present):
        """Refresh the panel from the model.

        ds_cross / us_cross: dict from cfg.cross_mode_cal_info(side) or None.
        ds_data_limits / us_data_limits: {'signal':[...], 'bg':[...]}
            pulled from roi_data_manager at data_dim (used when NOT
            cross-mode), or None if not present.
        ds_present / us_present: whether the respective cal file is loaded.
        """
        for ind in (0, 1):
            side = self._SIDES[ind]
            present = ds_present if side == 'ds' else us_present
            cross = ds_cross if side == 'ds' else us_cross
            data_lim = ds_data_limits if side == 'ds' else us_data_limits
            if not present:
                self._write_cell(ind, None, False)
            elif cross is not None:
                self._write_cell(ind, cross['signal_roi_limits'], True)
            elif data_lim is not None and data_lim.get('signal') is not None:
                self._write_cell(ind, data_lim['signal'], False)
            else:
                self._write_cell(ind, None, False)
        for ind in (2, 3):
            side = self._SIDES[ind]
            present = ds_present if side == 'ds' else us_present
            cross = ds_cross if side == 'ds' else us_cross
            data_lim = ds_data_limits if side == 'ds' else us_data_limits
            if not present:
                self._write_cell(ind, None, False)
            elif cross is not None:
                self._write_cell(ind, cross['bg_roi_limits'], True)
            elif data_lim is not None and data_lim.get('bg') is not None:
                self._write_cell(ind, data_lim['bg'], False)
            else:
                self._write_cell(ind, None, False)
        self.setVisible(bool(ds_present or us_present))


class CenteredQLabel(QtWidgets.QLabel):
    def __init__(self, *args, **kwargs):
        super(CenteredQLabel, self).__init__(*args, **kwargs)
        self.setAlignment(QtCore.Qt.AlignVCenter | QtCore.Qt.AlignHCenter)


class IntegerTextField(QtWidgets.QLineEdit):
    def __init__(self, *args, **kwargs):
        super(IntegerTextField, self).__init__(*args, **kwargs)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.setValidator(QtGui.QIntValidator())

class IntegerSpinBox(DoubleSpinBoxAlignRight):
    def __init__(self, *args, **kwargs):
        super().__init__()
    
        self.setDecimals(0)
        self.setMinimum(0)
        self.setMaximum(10000)
        self.setSingleStep(1)
        
class SpectrumViewBox(pg.ViewBox):
    """Viewbox that mirrors the Temperature-tab spectrum interaction:
    left-drag to rect-zoom, right-click to auto-range (unzoom) rather than
    opening pyqtgraph's default context menu."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setMouseMode(self.RectMode)
        self.enableAutoRange(self.XYAxes, True)

    def mouseClickEvent(self, ev):
        if ev.button() == QtCore.Qt.MouseButton.RightButton:
            self.enableAutoRange(enable=1)
            ev.accept()
        else:
            super().mouseClickEvent(ev)


class CalibrationSpecWidget(QtWidgets.QWidget):
    """Single-side 1D calibration spectrum viewer, used for the DS Cal / US Cal
    1D tabs. Read-only — just renders whatever the controller pushes in via
    plot_data(x, y). Empty x/y clears the plot (fresh/no-cal state)."""
    def __init__(self, color, *args, **kwargs):
        super().__init__()
        self._layout = QtWidgets.QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)

        self._pg_layout_widget = pg.GraphicsLayoutWidget()
        self._pg_layout = pg.GraphicsLayout()
        self._pg_layout.setContentsMargins(0, 0, 0, 0)

        self._plot = pg.PlotItem(viewBox=SpectrumViewBox())
        self._view_box = self._plot.getViewBox()
        self._plot.showAxis('top', show=True)
        self._plot.showAxis('right', show=True)
        self._plot.getAxis('top').setStyle(showValues=False)
        self._plot.getAxis('right').setStyle(showValues=False)
        self._plot.getAxis('left').setStyle(showValues=True)
        self._plot.setLabel('bottom', '&lambda; (nm)')

        self._data_item = pg.PlotDataItem(pen=pg.mkPen(color, width=1.0))
        self._data_item.setDownsampling(True)
        self._plot.addItem(self._data_item)

        self._pg_layout.addItem(self._plot)
        self._pg_layout_widget.addItem(self._pg_layout)
        self._layout.addWidget(self._pg_layout_widget)

    def plot_data(self, x, y):
        if x is not None and y is not None and len(x):
            mx = np.amax(y) * 1.1
            if mx < 2:
                mx = 2
            self._view_box.setYRange(-1, mx)
            self._data_item.setData(x, y)
        else:
            self._data_item.setData([], [])


class RoiSpectraWidget(QtWidgets.QWidget):
    mouse_moved = QtCore.pyqtSignal(float, float)


    def __init__(self, *args, **kwargs):
        super().__init__()

        self._layout = QtWidgets.QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)

        self._pg_us_layout_widget = pg.GraphicsLayoutWidget()
        self._pg_us_layout = pg.GraphicsLayout()
        self._pg_us_layout.setContentsMargins(0, 0, 0, 0)
        self._pg_us_layout.layout.setVerticalSpacing(0)
        
        self._us_plot = pg.PlotItem(viewBox=SpectrumViewBox())
        self._us_view_box = self._us_plot.getViewBox()
        
        self._us_plot.showAxis('top', show=True)
        self._us_plot.showAxis('right', show=True)
        self._us_plot.getAxis('top').setStyle(showValues=False)
        self._us_plot.getAxis('right').setStyle(showValues=False)
        self._us_plot.getAxis('left').setStyle(showValues=True)
        self._us_plot.setTitle("Upstream", color=QColor(colors['upstream']), size='20pt')
        self._us_plot.setLabel('bottom', '&lambda; (nm)')
        #self._us_plot.setMinimumWidth(120)
        
        #self._us_plot.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self._pg_us_layout.addItem(self._us_plot)
        self._pg_us_layout_widget.addItem(self._pg_us_layout)

        self._pg_ds_layout_widget = pg.GraphicsLayoutWidget()
        self._pg_ds_layout = pg.GraphicsLayout()
        self._pg_ds_layout.setContentsMargins(0, 0, 0, 0)
        self._pg_ds_layout.layout.setVerticalSpacing(0)

        self._ds_plot = pg.PlotItem(viewBox=SpectrumViewBox())
        self._ds_view_box = self._ds_plot.getViewBox()
        self._ds_plot.showAxis('top', show=True)
        self._ds_plot.showAxis('right', show=True)
        self._ds_plot.getAxis('top').setStyle(showValues=False)
        self._ds_plot.getAxis('right').setStyle(showValues=False)
        self._ds_plot.getAxis('left').setStyle(showValues=True)
        self._ds_plot.setTitle("Downstream", color=QColor(colors['downstream']), size='20pt')
        self._ds_plot.setLabel('bottom', '&lambda; (nm)')
        #self._ds_plot.setMinimumWidth(120)
        
        #self._ds_plot.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self._pg_ds_layout.addItem(self._ds_plot)
        self._pg_ds_layout_widget.addItem(self._pg_ds_layout)


        self.plots_widget = QtWidgets.QWidget()
        self._plots_widget_layout = QtWidgets.QHBoxLayout(self.plots_widget)
        self._plots_widget_layout.setContentsMargins(0, 0, 0, 0)
        self._plots_widget_layout.setSpacing(0)
        # Equal stretch keeps DS and US the same width. Without it the split
        # follows sizeHint, and a pyqtgraph view's sizeHint is just its
        # current size — so after a single->dual switch (DS had the full
        # row) the old widths stuck. Matches TemperatureSpectrumWidget.
        self._plots_widget_layout.addWidget(self._pg_ds_layout_widget, 1)
        self._plots_widget_layout.addWidget(self._pg_us_layout_widget, 1)
        
        self._layout.addWidget(self.plots_widget)

        self._ds_data_item = pg.PlotDataItem(pen=pg.mkPen("#fff", width=1.0))
        self._ds_data_item.setDownsampling(True)
        self._ds_plot.addItem(self._ds_data_item)

        self._us_data_item = pg.PlotDataItem(pen=pg.mkPen("#fff", width=1.0))
        self._us_data_item.setDownsampling(True)
        self._us_plot.addItem(self._us_data_item)
        
    def plot_ds_data(self, x, y):
        if len(y):
            mx = np.amax(y)*1.1
            if mx < 2:
                mx = 2
            self._ds_view_box.setYRange(-1,mx)
        self._ds_data_item.setData(x, y)

    def plot_us_data(self, x, y):
        if len(y):
            mx = np.amax(y)*1.1
            if mx < 2:
                mx = 2
            self._us_view_box.setYRange(-1,mx)
        self._us_data_item.setData(x, y)

    def set_mode(self, mode):
        dual = mode == 'dual'
        self._pg_us_layout_widget.setVisible(dual)
        if dual:
            self._ds_plot.setTitle("Downstream", color=QColor(colors['downstream']), size='20pt')
        else:
            # This tab shows the raw 1D ROI-extracted counts vs wavelength — call
            # it "Spectrum", not "Temperature" (that name belongs on the fit view).
            self._ds_plot.setTitle("Spectrum", color=QColor(colors['downstream']), size='20pt')


class RoiImageWidget(QtWidgets.QWidget):
    mouse_moved = QtCore.pyqtSignal(float, float)
    #mouse_left_clicked = QtCore.pyqtSignal(float, float)
    #mouse_left_double_clicked = QtCore.pyqtSignal(float, float)

    rois_changed = QtCore.pyqtSignal(list)

    def __init__(self, roi_num=1, roi_colors=((255, 255, 0)), *args, **kwargs):
        super(RoiImageWidget, self).__init__(*args, **kwargs)
        self.roi_num = roi_num
        self.roi_colors = roi_colors
        self.rectangle = None
        self.pg_widget = pg.GraphicsLayoutWidget()
        self.pg_layout = self.pg_widget.ci
        self.pg_layout.setContentsMargins(0, 10, 15, 0)
        self.pg_viewbox = self.pg_layout.addViewBox(1, 1, lockAspect=False)
        self.pg_viewbox.invertY(True)

        self.bottom_axis = pg.AxisItem('bottom',  linkView=self.pg_viewbox)
        self.bottom_axis.setLabel('&lambda; (nm)')
        self.left_axis = pg.AxisItem('left', linkView=self.pg_viewbox)

        self.pg_layout.addItem(self.bottom_axis, 2, 1)
        self.pg_layout.addItem(self.left_axis, 1, 0)

        self.pg_img_item = pg.ImageItem()
      
        self.pg_viewbox.addItem(self.pg_img_item)

        # Define your custom colors
        custom_colors = [(49, 52, 138),  
                        (112, 186,234),  
                        (207,223,96), 
                        (222,131,46), 
                        (119,31,28)]  
        # Create a ColorMap using the custom colors
        cmap = ColorMap(pos=[0, 0.25, 0.5, 0.75, 1], color=custom_colors)

        self.pg_hist_item = HistogramLUTItem(self.pg_img_item)#, orientation='vertical',
                                            #)
        self.pg_hist_item.axis.setStyle(showValues=False)
        self.pg_hist_item.setFixedWidth(70)

        self.pg_hist_item.gradient.setColorMap(cmap)

        self.pg_layout.addItem(self.pg_hist_item, 1, 2, 1, 3)

        self._layout = QtWidgets.QVBoxLayout()
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(self.pg_widget)
        self.status_bar = StatusBar()
        self._layout.addWidget(self.status_bar)
        self.setLayout(self._layout)
        self.add_rois()
        self.modify_mouse_behavior()

    def set_wavelength_calibration(self, rectangle):
        if self.rectangle != rectangle:
            self.rectangle = rectangle
            # setRect requires the image item to have a shape; when no image is
            # loaded yet (fresh cal-image viewer waiting for data), just store
            # the rectangle. plot_image will re-apply it once an image lands.
            if self.pg_img_item.image is not None:
                self.pg_img_item.setRect(*rectangle)
            x_min = self.rectangle[0]
            x_max = self.rectangle[0]+ self.rectangle[2]
            y_min = self.rectangle[1]
            y_max = self.rectangle[1]+ self.rectangle[3]
            self.pg_viewbox.setLimits(xMin=x_min, xMax=x_max,
                                    yMin=y_min, yMax=y_max)
            self.pg_viewbox.autoRange()

    def add_rois(self):
        self.rois = []
        for ind in range(self.roi_num):
            self.rois.append(ImgROI((25, 25), (150, 150),
                                    pen=pg.mkPen(self.roi_colors[ind], width=2),
                                    active_pen=pg.mkPen('r', width=3)))
            self.pg_viewbox.addItem(self.rois[-1])
            self.rois[-1].sigRegionChanged.connect(self.roi_changed)

    def set_mode(self, mode):
        """Hide the us data ROI (index 1) and us background ROI (index 3) in single-sided mode."""
        if not hasattr(self, 'rois') or len(self.rois) < 4:
            return
        dual = mode == 'dual'
        self.rois[1].setVisible(dual)
        self.rois[3].setVisible(dual)

    def get_roi_limits(self):
        roi_limits = []
        for roi in self.rois:
            roi_pos_x = roi.pos()[0]
            roi_size_x = roi.size()[0]
            if self.rectangle is not None and self.pg_img_item.image is not None:
                roi_pos_x =   (roi_pos_x-self.rectangle[0]) *self.pg_img_item.image.shape[0] /self.rectangle[2]
                roi_size_x = roi_size_x / self.rectangle[2]*self.pg_img_item.image.shape[0]
            limit = [int(round(roi_pos_x)), int(round(roi_pos_x + roi_size_x)),
                               roi.pos()[1], roi.pos()[1] + roi.size()[1]]
            roi_limits.append(limit)
        return roi_limits

    def roi_changed(self, *args):
        changed_roi = args[0]
        i = self.rois.index(changed_roi)
        changed_roi_x = [changed_roi.pos()[0], changed_roi.size()[0]]
        roi: ImgROI
        
        for roi in self.rois:
            roi.blockSignals(True)
            roi_pos = roi.pos()
            roi_size = roi.size()
            if roi_pos[0] != changed_roi_x[0]:
                roi_pos[0]=changed_roi_x[0]
                roi.setPos(roi_pos)
            if roi_size[0] != changed_roi_x[1]:
                roi_size[0]=changed_roi_x[1]
                roi.setSize(roi_size)
            roi.blockSignals(False)
        
        limits = self.get_roi_limits()
        #print(limits)
        self.rois_changed.emit(limits)

    def update_roi(self, ind, roi_limits):
        

        pos = [roi_limits[0], roi_limits[2]]
        size = [roi_limits[1] - roi_limits[0],
                                roi_limits[3] - roi_limits[2]]
        # Convert pixel-space limits to viewbox (wavelength) coords only when
        # both the wavelength rectangle AND the underlying image are available.
        # After a config switch that cleared a cal-image viewer, `rectangle`
        # can still carry the previous config's calibration but `image` is None.
        if self.rectangle is not None and self.pg_img_item.image is not None:
            pos[0] = int(round(self.rectangle[0] + pos[0] /self.pg_img_item.image.shape[0] *self.rectangle[2]))
            size[0] = int(round(size[0] * (self.rectangle[2]/self.pg_img_item.image.shape[0])))
        
        self.rois[ind].blockSignals(True)
        self.rois[ind].setPos(pos)
        self.rois[ind].setSize(size)
        self.rois[ind].blockSignals(False)

        for roi in self.rois:
            p = roi.pos()
            s = roi.size()
            if p[0] != pos[0] or s[0] != size[0]:
                roi .blockSignals(True)
                p[0] = pos[0]
                s[0] = size[0]
                roi.setPos(p)
                roi.setSize(s)
                roi .blockSignals(False)

    def plot_image(self, data):
        self.pg_img_item.setImage(data)
        # If a wavelength rectangle was set before the image arrived, apply it now.
        if self.rectangle is not None:
            self.pg_img_item.setRect(*self.rectangle)
        '''if self.rectangle != None:
            x_min = self.rectangle[0]
            x_max = self.rectangle[0]+ self.rectangle[2]
            y_min = self.rectangle[1]
            y_max = self.rectangle[1]+ self.rectangle[3]
            self.pg_viewbox.setLimits(xMin=x_min, xMax=x_max,
                                    yMin=y_min, yMax=y_max)
        else:
            
            x_max, y_max = data.shape
            self.pg_viewbox.setLimits(xMin=0, xMax=x_max,
                                    yMin=0, yMax=y_max)
        '''
    @property
    def img_data(self):
        return self.pg_img_item.image

    def mouseMoved(self, pos):
        pos = self.pg_img_item.mapFromScene(pos)
        self.mouse_moved.emit(pos.x(), pos.y())

    def modify_mouse_behavior(self):
        self.pg_viewbox.setMouseMode(self.pg_viewbox.RectMode)
        self.pg_layout.scene().sigMouseMoved.connect(self.mouseMoved)
        self.pg_viewbox.mouseClickEvent = self.myMouseClickEvent

    def myMouseClickEvent(self, ev):
        if ev.button() == QtCore.Qt.MouseButton.RightButton or \
                (ev.button() == QtCore.Qt.MouseButton.LeftButton and
                         ev.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier):
            self.pg_viewbox.autoRange()
        ev.accept()

class ImgROI(pg.ROI):

    def __init__(self, pos, size, pen, active_pen):
        super(ImgROI, self).__init__(pos, size, False, True)

        self.setPen(pen)
        self.active_pen = active_pen

        self.addScaleHandle([1, 0.5], [0, 0.5],
                            item=CustomHandle(7.5, typ='f', pen=pen, activePen=active_pen, parent=self))
        self.addScaleHandle([0.5, 1], [0.5, 0],
                            item=CustomHandle(7.5, typ='f', pen=pen, activePen=active_pen, parent=self))
        self.addScaleHandle([0, 0.5], [1, 0.5],
                            item=CustomHandle(7.5, typ='f', pen=pen, activePen=active_pen, parent=self))
        self.addScaleHandle([0.5, 0], [0.5, 1],
                            item=CustomHandle(7.5, typ='f', pen=pen, activePen=active_pen, parent=self))

    def hoverEvent(self, ev):
        hover = False
        if not ev.isExit():
            if ev.acceptDrags(QtCore.Qt.MouseButton.LeftButton):
                hover = True
            for btn in [QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.MouseButton.RightButton, QtCore.Qt.MouseButton.MiddleButton]:
                # Check if the acceptedMouseButtons mask includes the button
                if (self.acceptedMouseButtons() & btn) and ev.acceptClicks(btn):
                    hover = True

        if hover:
            self.currentPen = self.active_pen
        else:
            self.currentPen = self.pen
        self.update()

    def addHandle(self, info, index=None):
        h = super(ImgROI, self).addHandle(info, index)
        h.setPos(info['pos'] * self.state['size'])
        return h


class CustomHandle(pg.graphicsItems.ROI.Handle):
    def __init__(self, radius, typ=None, pen=pg.mkPen(200, 200, 220), parent=None, deletable=False,
                 activePen=pg.mkPen(255, 255, 0)):
        super(CustomHandle, self).__init__(radius, typ=typ, pen=pen, parent=parent, deletable=deletable)

        self.pen = pen
        self.activePen = activePen

    def hoverEvent(self, ev):
        hover = False
        if not ev.isExit():
            if ev.acceptDrags(QtCore.Qt.MouseButton.LeftButton):
                hover = True
            for btn in [QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.MouseButton.RightButton, QtCore.Qt.MouseButton.MiddleButton]:
                if (self.acceptedMouseButtons() & btn) and ev.acceptClicks(btn):
                    hover = True

        if hover:
            self.currentPen = self.activePen
        else:
            self.currentPen = self.pen
        self.update()

    def mouseDragEvent(self, ev):
        super(CustomHandle, self).mouseDragEvent(ev)
        if ev.isFinish():
            self.currentPen = self.pen
        elif ev.isStart():
            self.currentPen = self.activePen

        if self.isMoving:  ## note: isMoving may become False in mid-drag due to right-click.
            self.currentPen = self.activePen
        self.update()
