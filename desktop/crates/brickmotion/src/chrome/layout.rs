//! Settings › Appearance › Interface layout: how the editor window is divided.
//!
//! - **Default** — the viewport fills the window; the ribbon, Browser, Properties, editors and
//!   timeline float over it as cards (the SolidCraft arrangement).
//! - **Studio** — a docked arrangement: the ribbon across the top, the Browser in a left column,
//!   Properties and the editors in a right column, the timeline along the bottom, and the
//!   viewport alone in the middle. Panels are pinned to their column and cannot be dragged.
//!
//! Everything that places chrome asks [`regions`] for its rects, so the two layouts differ in
//! this one file plus the "docked" branches of the pinned panels.
use egui::{Rect, pos2};

use crate::BrickMotionApp;

/// The pref value of each layout, as kept in `preferences.toml`.
pub const DEFAULT: &str = "default";
pub const STUDIO: &str = "studio";

/// The order and titles shown in Settings.
pub const IDS: [&str; 2] = [DEFAULT, STUDIO];
pub const TITLES: [&str; 2] = ["Default", "Studio"];

/// Width of the docked left column (Browser).
pub const LEFT_W: f32 = 300.0;
/// Width of the docked right column (Properties and the editors): a float panel plus its gaps.
pub const RIGHT_W: f32 = super::float_panel::WIDTH + 2.0 * GAP;
/// Space between docked cards and around the viewport.
pub const GAP: f32 = 8.0;
/// The viewport keeps at least this width before the columns give way.
const MIN_VIEW_W: f32 = 360.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Kind {
    #[default]
    Default,
    Studio,
}

impl Kind {
    pub fn from_pref(s: &str) -> Kind {
        if s == STUDIO {
            Kind::Studio
        } else {
            Kind::Default
        }
    }
}

/// What the Studio layout shows this frame, besides the fixed parts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Shown {
    /// The Browser column beside the left rail.
    pub left: bool,
    /// The Properties / editors column beside the right rail.
    pub right: bool,
    /// The tool strip above the timeline (Animate).
    pub strip: bool,
}

impl Default for Shown {
    fn default() -> Self {
        Shown {
            left: true,
            right: true,
            strip: false,
        }
    }
}

/// Where each part of the chrome goes this frame.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Regions {
    /// The whole area under the title bar.
    pub all: Rect,
    /// Where the viewport (and the overlays anchored to it) draws.
    pub view: Rect,
    /// Floating editors and the inspector are placed in here.
    pub panels: Rect,
    /// The Browser is placed in here.
    pub browser: Rect,
    /// The docked left column, when the layout has one.
    pub left: Option<Rect>,
    /// The docked right column, when the layout has one.
    pub right: Option<Rect>,
    /// Studio: the icon rail at the far left (Browser tabs).
    pub left_rail: Option<Rect>,
    /// Studio: the icon rail on the inner edge of the right column (editors).
    pub right_rail: Option<Rect>,
    /// Studio: the bar over the viewport (document name, exports).
    pub top_bar: Option<Rect>,
    /// Studio, Animate: the tool strip between the viewport and the timeline.
    pub strip: Option<Rect>,
    /// Height kept clear for the timeline along the bottom (0 in Build).
    pub timeline: f32,
}

impl Regions {
    /// True in the Studio layout: the chrome sits beside the viewport, not over it.
    pub fn docked(&self) -> bool {
        self.left_rail.is_some() || self.left.is_some() || self.right.is_some()
    }
}

/// The layout the user chose.
pub fn kind(app: &BrickMotionApp) -> Kind {
    Kind::from_pref(&app.prefs.interface_layout)
}

/// Width of the left rail (icon over a short label).
pub const LEFT_RAIL_W: f32 = 60.0;
/// Width of the right rail (icons only).
pub const RIGHT_RAIL_W: f32 = 44.0;
/// Height of the bar over the viewport.
pub const TOP_BAR_H: f32 = 40.0;
/// Height of the tool strip above the timeline.
pub const STRIP_H: f32 = 52.0;

/// Splits `all` (the area under the title bar) for `kind`. `timeline` is the timeline card's
/// shown height, 0 when there is none; `ribbon` the height the ribbon takes at the top.
pub fn split(kind: Kind, all: Rect, timeline: f32, ribbon: f32, shown: Shown) -> Regions {
    let tl_clear = if timeline > 0.0 { timeline + 16.0 } else { 0.0 };
    match kind {
        Kind::Default => {
            let safe_bottom = (all.bottom() - tl_clear).max(all.top() + ribbon + 120.0);
            let below = Rect::from_min_max(
                pos2(all.left(), all.top() + ribbon),
                pos2(all.right(), safe_bottom),
            );
            Regions {
                all,
                view: all,
                panels: below,
                browser: below,
                left: None,
                right: None,
                left_rail: None,
                right_rail: None,
                top_bar: None,
                strip: None,
                timeline,
            }
        }
        Kind::Studio => {
            let top = all.top() + ribbon;
            let strip_h = if shown.strip { STRIP_H } else { 0.0 };
            let strip_top = (all.bottom() - tl_clear - strip_h).max(top + 160.0);
            let bottom = strip_top - GAP;
            let strip = shown.strip.then(|| {
                Rect::from_min_max(
                    pos2(all.left() + GAP, strip_top),
                    pos2(all.right() - GAP, strip_top + strip_h),
                )
            });
            // Rails always; the columns only while there is room, the right one going last.
            let rails = LEFT_RAIL_W + RIGHT_RAIL_W + 2.0 * GAP;
            let room = all.width() - MIN_VIEW_W - rails;
            let right_w = if shown.right && room >= RIGHT_W {
                RIGHT_W
            } else {
                0.0
            };
            let left_w = if shown.left && room >= LEFT_W + right_w {
                LEFT_W
            } else {
                0.0
            };
            let mut x = all.left() + GAP;
            let left_rail = Rect::from_min_max(pos2(x, top), pos2(x + LEFT_RAIL_W, bottom));
            x += LEFT_RAIL_W + GAP;
            let left = (left_w > 0.0).then(|| {
                let r = Rect::from_min_max(pos2(x, top), pos2(x + left_w - GAP, bottom));
                x += left_w - GAP;
                r
            });
            x += if left.is_some() { GAP } else { 0.0 };
            let mut xr = all.right();
            let right = (right_w > 0.0).then(|| {
                xr -= right_w;
                Rect::from_min_max(pos2(xr, top), pos2(xr + right_w, bottom))
            });
            if right.is_none() {
                xr -= GAP;
            }
            let right_rail = Rect::from_min_max(pos2(xr - RIGHT_RAIL_W, top), pos2(xr, bottom));
            xr -= RIGHT_RAIL_W + GAP;
            let top_bar = Rect::from_min_max(pos2(x, top), pos2(xr, top + TOP_BAR_H));
            let view = Rect::from_min_max(pos2(x, top_bar.bottom() + 4.0), pos2(xr, bottom));
            Regions {
                all,
                view,
                panels: right.unwrap_or(view),
                browser: left.unwrap_or(view),
                left,
                right,
                left_rail: Some(left_rail),
                right_rail: Some(right_rail),
                top_bar: Some(top_bar),
                strip,
                timeline,
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use egui::vec2;

    fn all() -> Rect {
        Rect::from_min_size(pos2(0.0, 40.0), vec2(1440.0, 860.0))
    }

    #[test]
    fn default_keeps_the_viewport_on_the_whole_window() {
        let r = split(Kind::Default, all(), 0.0, 80.0, Shown::default());
        assert_eq!(r.view, all());
        assert!(!r.docked());
        assert_eq!(r.panels.top(), 120.0);
    }

    #[test]
    fn studio_columns_and_viewport_do_not_overlap() {
        for (timeline, strip) in [(0.0, false), (260.0, true)] {
            let shown = Shown {
                strip,
                ..Shown::default()
            };
            let r = split(Kind::Studio, all(), timeline, 80.0, shown);
            let (l, rt) = (r.left.unwrap(), r.right.unwrap());
            let (lr, rr) = (r.left_rail.unwrap(), r.right_rail.unwrap());
            assert!(lr.right() <= l.left() && l.right() <= r.view.left());
            assert!(r.view.right() <= rr.left() && rr.right() <= rt.left());
            assert!(r.top_bar.unwrap().bottom() <= r.view.top());
            if let Some(s) = r.strip {
                assert!(r.view.bottom() <= s.top());
                assert!(s.bottom() <= all().bottom() - timeline);
            }
            assert!(r.view.top() >= 120.0);
            assert!(
                r.view.bottom() <= all().bottom() - if timeline > 0.0 { timeline } else { 0.0 }
            );
            assert!(r.view.width() >= MIN_VIEW_W);
        }
    }

    #[test]
    fn narrow_windows_drop_the_columns() {
        let narrow = Rect::from_min_size(pos2(0.0, 0.0), vec2(800.0, 700.0));
        let r = split(Kind::Studio, narrow, 0.0, 80.0, Shown::default());
        assert!(r.left.is_none() || r.right.is_none());
        assert!(r.left_rail.is_some() && r.right_rail.is_some());
        assert!(r.view.width() >= MIN_VIEW_W);
    }

    #[test]
    fn hiding_a_column_gives_its_room_to_the_viewport() {
        let open = split(Kind::Studio, all(), 0.0, 80.0, Shown::default());
        let shut = split(
            Kind::Studio,
            all(),
            0.0,
            80.0,
            Shown {
                left: false,
                right: false,
                strip: false,
            },
        );
        assert!(shut.left.is_none() && shut.right.is_none());
        assert!(shut.view.width() > open.view.width() + LEFT_W + RIGHT_W - 2.0 * GAP - 1.0);
    }

    #[test]
    fn unknown_pref_is_default() {
        assert_eq!(Kind::from_pref("weird"), Kind::Default);
        assert_eq!(Kind::from_pref(STUDIO), Kind::Studio);
    }
}
