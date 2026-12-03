//! The Keys panel's Flight path group: where the picked points are, how far a move reaches along
//! the path, and the tools that reshape or re-time the picked stretch.
use egui::{Align2, FontId, Rect, Sense, Ui, pos2, vec2};

use super::float_panel::{group_heading, links};
use super::keys_panel::number_field;
use super::widgets::{footnote, hairline, inset_group, slider_row};
use crate::BrickMotionApp;
use crate::flight_path as path;
use crate::flight_points::Speed;

pub fn show(ui: &mut Ui, app: &mut BrickMotionApp) {
    let Some(info) = path::info(app) else { return };
    let t = app.theme;
    let note = match info.picked {
        0 => format!("{} points", info.points),
        n => format!("{n} of {} points", info.points),
    };
    group_heading(ui, &t, "Flight path", &note);
    inset_group(ui, |ui| {
        if let Some(at) = info.at {
            let prefix = if info.picked > 1 { "Centre" } else { "Point" };
            for (i, (axis, value)) in [("X", at.x), ("Y", at.y), ("Z", at.z)]
                .into_iter()
                .enumerate()
            {
                let label = format!("{prefix} {axis}");
                let (rect, _) =
                    ui.allocate_exact_size(vec2(ui.available_width(), 34.0), Sense::hover());
                ui.painter().text(
                    pos2(rect.left() + 12.0, rect.center().y),
                    Align2::LEFT_CENTER,
                    &label,
                    FontId::proportional(12.5),
                    t.text1,
                );
                let field = Rect::from_min_max(
                    pos2(rect.right() - 96.0, rect.top() + 6.0),
                    pos2(rect.right() - 10.0, rect.bottom() - 6.0),
                );
                if let Some(v) =
                    number_field(ui, ("path-point", i), &label, field, &format!("{value:.2}"))
                {
                    let mut by = [0.0; 3];
                    by[i] = v - value;
                    path::nudge(app, bm::Vec3::new(by[0], by[1], by[2]));
                }
                hairline(ui);
            }
        }
        let mut reach = app.flights.reach as f64;
        let show = |v: f64| {
            if v < 0.5 {
                "Picked only".to_owned()
            } else {
                format!("{v:.0} each side")
            }
        };
        let parse = |s: &str| s.trim().parse::<f64>().ok();
        slider_row(
            ui,
            &t,
            "path_reach",
            "Reach",
            &mut reach,
            0.0..=4.0,
            1.0,
            show,
            parse,
            true,
        );
        app.flights.reach = reach.round().clamp(0.0, 4.0) as usize;
        hairline(ui);
        let mut shape: Vec<&str> = Vec::new();
        if info.bends {
            shape.push("Smooth");
        }
        if info.span {
            shape.push("Straighten");
        }
        shape.push("Select All");
        if info.bends {
            shape.push("Remove");
        }
        match links(ui, &t, &shape).map(|i| shape[i]) {
            Some("Smooth") => path::soften(app),
            Some("Straighten") => path::straighten(app),
            Some("Select All") => path::select_all(app),
            Some(_) => path::delete_picked(app),
            None => {}
        }
        hairline(ui);
        match links(ui, &t, &["Even Speed", "Ease In and Out"]) {
            Some(0) => path::retime(app, Speed::Even),
            Some(_) => path::retime(app, Speed::Ease),
            None => {}
        }
    });
    let scope = if info.span {
        "Speed applies between the first and last picked points."
    } else {
        "Speed applies to the whole flight."
    };
    footnote(ui, &t, scope);
}
