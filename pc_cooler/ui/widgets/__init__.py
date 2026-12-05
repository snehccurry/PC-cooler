"""PC Cooler widget kit — import everything from here::

    from pc_cooler.ui.widgets import Button, Card, ChipGroup, TextField, ...

Conventions shared by every widget:

* Colours are read from ``theme.current().palette`` at paint time, so widgets follow theme
  switches without rebuilding.
* Programmatic setters (``set_value``, ``set_mask``, ``set_time_str`` …) never emit the
  change signal; user interaction does. (Qt-native ``toggled`` on Toggle/Checkbox is the
  exception — use ``clicked`` for user-only changes.)
* Custom focusable widgets show a 2 px accent focus ring (offset 2 px) only for keyboard focus.
"""

from __future__ import annotations

from pc_cooler.ui.widgets.banner import BANNER_TONES, InlineBanner
from pc_cooler.ui.widgets.buttons import SIZES as BUTTON_SIZES
from pc_cooler.ui.widgets.buttons import VARIANTS as BUTTON_VARIANTS
from pc_cooler.ui.widgets.buttons import Button, IconButton, LinkButton
from pc_cooler.ui.widgets.card import Card
from pc_cooler.ui.widgets.checkbox import Checkbox
from pc_cooler.ui.widgets.chips import Chip, ChipGroup, DayChips, SegmentedControl, normalize_options
from pc_cooler.ui.widgets.empty_state import EmptyState, IconMedallion
from pc_cooler.ui.widgets.inputs import (
    FieldFrame,
    Slider,
    Stepper,
    TextArea,
    TextField,
    TimeField,
    WheelGuard,
    install_wheel_guard,
    style_completer,
)
from pc_cooler.ui.widgets.labels import (
    BADGE_TONES,
    Badge,
    Caption,
    ElidedLabel,
    Heading,
    Kbd,
    Label,
    Micro,
    SectionHeader,
)
from pc_cooler.ui.widgets.list_row import ListRow
from pc_cooler.ui.widgets.menu import Menu, is_windows_11, round_window_corners
from pc_cooler.ui.widgets.page import PageHeader, PageScroll
from pc_cooler.ui.widgets.pill_list import PillList
from pc_cooler.ui.widgets.popover import Popover
from pc_cooler.ui.widgets.popup import PRIORITIES, FloatingPanel, PopupStack, compute_layout, paint_shadow
from pc_cooler.ui.widgets.progress_ring import ProgressRing
from pc_cooler.ui.widgets.range_slider import RangeSlider
from pc_cooler.ui.widgets.select import Select
from pc_cooler.ui.widgets.settings_row import Divider, SettingsGroup, SettingsRow
from pc_cooler.ui.widgets.sheet import ConfirmSheet, SheetContent, SheetHost
from pc_cooler.ui.widgets.toast import TOAST_KINDS, ToastHost
from pc_cooler.ui.widgets.toggle import Toggle

__all__ = [
    "BADGE_TONES",
    "BANNER_TONES",
    "BUTTON_SIZES",
    "BUTTON_VARIANTS",
    "PRIORITIES",
    "TOAST_KINDS",
    "Badge",
    "Button",
    "Caption",
    "Card",
    "Checkbox",
    "Chip",
    "ChipGroup",
    "ConfirmSheet",
    "DayChips",
    "Divider",
    "ElidedLabel",
    "EmptyState",
    "FieldFrame",
    "FloatingPanel",
    "Heading",
    "IconButton",
    "IconMedallion",
    "InlineBanner",
    "Kbd",
    "Label",
    "LinkButton",
    "ListRow",
    "Menu",
    "Micro",
    "PageHeader",
    "PageScroll",
    "PillList",
    "Popover",
    "PopupStack",
    "ProgressRing",
    "RangeSlider",
    "SectionHeader",
    "SegmentedControl",
    "Select",
    "SettingsGroup",
    "SettingsRow",
    "SheetContent",
    "SheetHost",
    "Slider",
    "Stepper",
    "TextArea",
    "TextField",
    "TimeField",
    "ToastHost",
    "Toggle",
    "WheelGuard",
    "compute_layout",
    "install_wheel_guard",
    "is_windows_11",
    "normalize_options",
    "paint_shadow",
    "round_window_corners",
    "style_completer",
]
