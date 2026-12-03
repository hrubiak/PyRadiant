"""Intensity-calibration provenance: raw name, collection date, settings.

Auto-saved configs pile up in <data folder>/config_backup/ and a bare
basename does not say which calibration a given .trs carries or when it was
collected. Each cal file's origin is now captured at load time, persisted in
the .trs, and shown under the filename in the calibration panel.

Run from the repo root:  python3 tests/test_calibration_provenance.py
"""

import datetime
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pyradiant.model.TemperatureModelConfiguration import TemperatureModelConfiguration

CAL_DIR = ('/Users/hrubiak/Library/CloudStorage/Box-Box/0 File pass/LH/'
           'Calibrations')
LEGACY_TRS = os.path.join(CAL_DIR, '20250915_Pt-wire_calibration_PIMAX4.trs')

XCAL = np.linspace(612.7487360596731, 787.1524568011935, 1024)
COLLECTED = datetime.datetime(2025, 9, 15, 13, 42, 7)

_results = []


def check(condition, label, detail=''):
    _results.append(bool(condition))
    print(f'[{"ok" if condition else "FAIL"}] {label}'
          + (f'\n         {detail}' if detail and not condition else ''))


class SpeLikeReader:
    """Stand-in for SpeFile: carries an acquisition time in the header."""

    def __init__(self, img, path):
        self.img = img
        self.x_calibration = XCAL
        self.filename = path
        self.num_frames = img.shape[0]
        self.date_time = COLLECTED
        self.detector = 'PI-MAX4'
        self.grating = '300 750nm'
        self.exposure_time = np.float32(0.5)
        self.EMIccd_gain = 2
        self.readout_mode = 'Normal'


class TifLikeReader:
    """Stand-in for TifFile: no acquisition time, so mtime is the fallback."""

    def __init__(self, img, path):
        self.img = img
        self.x_calibration = XCAL
        self.filename = path
        self.num_frames = 1
        self.detector = 'Photron'
        self.grating = ''
        self.exposure_time = 0
        self.gain = 1


def cal_stack(n=5):
    return np.stack([np.full((64, 1024), f + 1.0) for f in range(n)])


def test_capture_from_spe():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, '20250915-W-lamp_00048.spe')
        open(path, 'wb').close()
        info = TemperatureModelConfiguration._calibration_info_from_reader(
            SpeLikeReader(cal_stack(), path), path)

    check(info['collected'] == COLLECTED.isoformat(timespec='seconds'),
          'acquisition time taken from the file header',
          f'got {info.get("collected")}')
    check(info['collected_source'] == 'file',
          'timestamp source recorded as "file"')
    check(info['detector'] == 'PI-MAX4', 'detector captured')
    check(info['grating'] == '300 750nm', 'grating captured')
    check(abs(info['exposure_time'] - 0.5) < 1e-6, 'exposure captured')
    check(info['gain'] == 2, 'EMIccd_gain captured as gain')
    check(info['num_frames'] == 5, 'frame count captured')
    check(info['readout_mode'] == 'Normal', 'readout mode captured')


def test_mtime_fallback():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'frame.tif')
        open(path, 'wb').close()
        info = TemperatureModelConfiguration._calibration_info_from_reader(
            TifLikeReader(np.zeros((64, 1024)), path), path)
    check(info['collected_source'] == 'mtime',
          'formats without an acquisition time fall back to mtime',
          f'got {info.get("collected_source")}')
    check(bool(info.get('collected')), 'mtime fallback still yields a timestamp')
    check('grating' not in info, 'empty grating is not recorded as a field')


def test_trs_roundtrip():
    cfg = TemperatureModelConfiguration()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'cal.spe')
        open(path, 'wb').close()
        reader = SpeLikeReader(cal_stack(), path)
        cfg.ds_calibration_img_file = reader
        cfg.ds_calibration_filename = path
        cfg.ds_calibration_info = cfg._calibration_info_from_reader(reader, path)
        cfg.ds_set_calibration_data()
        for m in (cfg.ds_temperature_model, cfg.us_temperature_model):
            m.calibration_parameter.standard_file_name = 'none'

        trs = os.path.join(d, 'out.trs')
        cfg.save_setting(trs)
        reloaded = TemperatureModelConfiguration()
        reloaded.load_setting(trs)

    before, after = cfg.ds_calibration_info, reloaded.ds_calibration_info
    check(after == before,
          'provenance survives a .trs round-trip',
          f'got {after}\n         expected {before}')
    check(str(reloaded.ds_calibration_filename).endswith('cal.spe'),
          'raw path survives the round-trip',
          f'got {reloaded.ds_calibration_filename}')
    # The stub reader rebuilt from the .trs should describe itself too —
    # _cal_mode_tag reads readout_mode off it.
    check(getattr(reloaded.ds_calibration_img_file, 'readout_mode', None) == 'Normal',
          'restored cal stub carries readout_mode',
          f'got {getattr(reloaded.ds_calibration_img_file, "readout_mode", None)!r}')
    check(getattr(reloaded.ds_calibration_img_file, 'detector', None) == 'PI-MAX4',
          'restored cal stub carries detector')


def test_legacy_trs_reports_unknown():
    if not os.path.exists(LEGACY_TRS):
        print('[skip] legacy .trs not available:', LEGACY_TRS)
        return
    cfg = TemperatureModelConfiguration()
    cfg.load_setting(LEGACY_TRS)
    check(cfg.ds_calibration_info is None,
          'a .trs written before this change reports provenance as unknown',
          f'got {cfg.ds_calibration_info}')
    check(cfg.ds_calibration_filename,
          'legacy .trs still carries the raw calibration path',
          f'got {cfg.ds_calibration_filename!r}')


def test_clear_drops_provenance():
    cfg = TemperatureModelConfiguration()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'cal.spe')
        open(path, 'wb').close()
        reader = SpeLikeReader(cal_stack(), path)
        cfg.ds_calibration_img_file = reader
        cfg.ds_calibration_filename = path
        cfg.ds_calibration_info = cfg._calibration_info_from_reader(reader, path)
        cfg.ds_set_calibration_data()
    cfg.clear_ds_calibration_image()
    check(cfg.ds_calibration_info is None,
          'clearing the calibration drops its provenance')


def main():
    test_capture_from_spe()
    test_mtime_fallback()
    test_trs_roundtrip()
    test_legacy_trs_reports_unknown()
    test_clear_drops_provenance()
    ok = all(_results)
    print('\nPASS' if ok else '\nFAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
