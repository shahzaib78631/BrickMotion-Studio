//! The Browser's Models tab: the engine's outline as a tree. Rebuilt only when the document's
//! structure changes; only the rows on screen are laid out, so a model with thousands of
//! submodel uses scrolls as fast as a small one.
use std::collections::{HashMap, HashSet};
use std::time::{Duration, Instant};

use egui::{Align2, FontId, Rect, Sense, Ui, pos2, vec2};

use crate::BrickMotionApp;
use crate::icons::{self, Icon};

const ROW_H: f32 = 24.0;
const INDENT: f32 = 16.0;

#[derive(Default)]
pub struct Tree {
    rows: Vec<bm::OutlineRow>,
    has_children: Vec<bool>,
    /// (document generation, structure version) the rows were built for.
    built_for: Option<(u64, u64)>,
    /// Open rows, by outline id.
    open: HashSet<String>,
    /// Pieces under each row, fetched when first needed; cleared on rebuild.
    pieces: HashMap<usize, Vec<u32>>,
    /// How many times the rows were rebuilt (tests read it).
    pub rebuilds: usize,
    /// How long the last `show` took.
    pub last_show: Duration,
}

/// What a click on a row does to the selection.
fn mode(m: egui::Modifiers) -> bm::SelectMode {
    if m.command {
        bm::SelectMode::Toggle
    } else if m.shift {
        bm::SelectMode::Add
    } else {
        bm::SelectMode::Replace
    }
}

impl Tree {
    /// Rebuilds from `s` when its document or structure changed. The root starts open.
    pub fn sync(&mut self, s: &bm::Session) {
        let key = (s.generation(), s.structure_version());
        if self.built_for == Some(key) {
            return;
        }
        let new_document = self.built_for.map(|k| k.0) != Some(key.0);
        self.rows = s.outline();
        self.has_children = vec![false; self.rows.len()];
        for r in &self.rows {
            if let Some(p) = r.parent {
                self.has_children[p] = true;
            }
        }
        if new_document {
            self.open.clear();
            self.open.insert("root".into());
        }
        self.pieces.clear();
        self.built_for = Some(key);
        self.rebuilds += 1;
    }

    /// The distinct submodels the outline shows.
    pub fn submodels(&self) -> usize {
        self.rows
            .iter()
            .filter(|r| !r.def.is_empty())
            .map(|r| r.def.as_str())
            .collect::<HashSet<_>>()
            .len()
    }

    pub fn len(&self) -> usize {
        self.rows.len()
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    /// Opens every row (tests, and Expand All).
    pub fn open_all(&mut self) {
        self.open = self.rows.iter().map(|r| r.id.clone()).collect();
    }

    /// Collapses every submodel back to the root row.
    pub fn collapse_all(&mut self) {
        self.open.clear();
        self.open.insert("root".into());
    }

    fn ancestors_open(&self, mut i: usize) -> bool {
        while let Some(p) = self.rows[i].parent {
            if !self.open.contains(&self.rows[p].id) {
                return false;
            }
            i = p;
        }
        true
    }

    /// The rows to show, in order. With a filter: rows whose name holds it (any case) and their
    /// ancestors, open or not.
    pub fn visible(&self, filter: &str) -> Vec<usize> {
        let f = filter.trim().to_lowercase();
        if f.is_empty() {
            return (0..self.rows.len())
                .filter(|&i| self.ancestors_open(i))
                .collect();
        }
        let mut keep = vec![false; self.rows.len()];
        for (i, r) in self.rows.iter().enumerate() {
            if r.name.to_lowercase().contains(&f) {
                let mut j = Some(i);
                while let Some(k) = j {
                    if keep[k] {
                        break;
                    }
                    keep[k] = true;
                    j = self.rows[k].parent;
                }
            }
        }
        (0..self.rows.len()).filter(|&i| keep[i]).collect()
    }

    fn pieces_of(&mut self, s: &bm::Session, i: usize) -> &[u32] {
        let id = &self.rows[i].id;
        self.pieces.entry(i).or_insert_with(|| s.pieces_of_row(id))
    }
}

/// The submodel rows whose pieces are all selected, outermost only (a selected row's own
/// submodels are in its video already).
fn selected_submodel_rows(app: &mut BrickMotionApp, selection: &HashSet<u32>) -> Vec<String> {
    let mut ids = Vec::new();
    let mut inside: Option<u32> = None;
    for i in 0..app.tree.rows.len() {
        let depth = app.tree.rows[i].depth;
        if inside.is_some_and(|d| depth > d) {
            continue;
        }
        inside = None;
        let row = &app.tree.rows[i];
        if row.def.is_empty() || row.pieces == 0 || row.unused {
            continue;
        }
        let id = row.id.clone();
        let pieces = app.tree.pieces_of(app.doc.session(), i);
        if !pieces.is_empty() && pieces.iter().all(|p| selection.contains(p)) {
            ids.push(id);
            inside = Some(depth);
        }
    }
    ids
}

/// The submodel focus path of row `i`: its ancestors' definitions down to it.
fn focus_path(app: &BrickMotionApp, i: usize) -> Vec<String> {
    let mut path = Vec::new();
    let mut cur = Some(i);
    while let Some(idx) = cur {
        let r = &app.tree.rows[idx];
        if !r.def.is_empty() {
            path.push(r.def.clone());
        }
        cur = r.parent;
    }
    path.reverse();
    path
}

/// What a tree row's menu asked for, done after the tree is drawn.
enum RowAction {
    /// Play the build of the row at this index.
    Play(usize),
    /// Lay out the parts of the row at this index.
    LayOut(usize),
    /// Open the Submodel / Side Build settings panel for the row at this index.
    BuildSettings(usize),
    /// Return from a laid-out preview back to the assembled model.
    ShowAssembled,
    Rename(String),
    ImportInto(String),
    Delete(String),
}

pub fn show(ui: &mut Ui, app: &mut BrickMotionApp, body_h: f32, pinned_h: bool) {
    let t0 = Instant::now();
    let t = app.theme;
    app.tree.sync(app.doc.session());
    let shown = app.tree.visible(&app.filter);
    let filtering = !app.filter.trim().is_empty();
    let selection: HashSet<u32> = app.doc.session().selection().into_iter().collect();
    let first_unused = shown.iter().position(|&i| app.tree.rows[i].unused);
    // One extra line for the "Not used" header.
    let lines = shown.len() + first_unused.is_some() as usize;
    let mut clicked: Option<(usize, egui::Modifiers)> = None;
    let mut dbl_clicked: Option<usize> = None;
    let mut toggled: Option<usize> = None;
    let mut exported: Option<(crate::FileExport, Option<String>)> = None;
    let mut video: Option<String> = None;
    let mut export_main_video = false;
    let mut row_action: Option<RowAction> = None;
    let content_h = (lines as f32 * ROW_H).max(ROW_H);
    let scroll_h = if pinned_h {
        body_h
    } else {
        content_h.min(body_h)
    };
    egui::ScrollArea::vertical()
        .id_salt("tree-list")
        .min_scrolled_height(scroll_h)
        .max_height(body_h)
        .auto_shrink([false, !pinned_h])
        .show_rows(ui, ROW_H, lines, |ui, range| {
            for line in range {
                let k = match first_unused {
                    Some(u) if line == u => {
                        let (r, _) = ui
                            .allocate_exact_size(vec2(ui.available_width(), ROW_H), Sense::hover());
                        ui.painter().text(
                            pos2(r.left() + 10.0, r.center().y),
                            Align2::LEFT_CENTER,
                            "Not used",
                            FontId::proportional(11.0),
                            t.text3,
                        );
                        continue;
                    }
                    Some(u) if line > u => line - 1,
                    _ => line,
                };
                let i = shown[k];
                let row = &app.tree.rows[i];
                let (rect, resp) =
                    ui.allocate_exact_size(vec2(ui.available_width(), ROW_H), Sense::click());
                let name = row.name.clone();
                resp.widget_info(|| egui::WidgetInfo::labeled(egui::Role::TreeItem, true, &name));
                let pieces_n = row.pieces;
                let all_selected = pieces_n > 0 && {
                    let p = app.tree.pieces_of(app.doc.session(), i);
                    !p.is_empty() && p.iter().all(|x| selection.contains(x))
                };
                let row = &app.tree.rows[i];
                if all_selected {
                    ui.painter().rect_filled(rect, t.radius, t.accent_bg());
                } else if resp.hovered() {
                    ui.painter().rect_filled(rect, t.radius, t.bg3);
                }
                let x = rect.left() + 4.0 + row.depth as f32 * INDENT;
                let y = rect.center().y;
                if app.tree.has_children[i] {
                    let open = filtering || app.tree.open.contains(&row.id);
                    let dr = Rect::from_center_size(pos2(x + 8.0, y), vec2(16.0, 16.0));
                    let d = ui.interact(dr, resp.id.with("disclosure"), Sense::click());
                    icons::paint(
                        ui,
                        if open { Icon::Down } else { Icon::Chevron },
                        dr.shrink(2.0),
                        12.0,
                        t.text3,
                    );
                    if d.clicked() && !filtering {
                        toggled = Some(i);
                    }
                }
                let dim = row.unused;
                let icon = if row.depth == 0 && !row.unused {
                    Icon::Brick
                } else {
                    Icon::Layers
                };
                icons::paint(
                    ui,
                    icon,
                    Rect::from_center_size(pos2(x + 26.0, y), vec2(14.0, 14.0)),
                    14.0,
                    if row.depth == 0 && !dim {
                        t.text2
                    } else {
                        t.text3
                    },
                );
                let mut right = rect.right() - 8.0;
                let count = ui.painter().text(
                    pos2(right, y),
                    Align2::RIGHT_CENTER,
                    row.pieces.to_string(),
                    FontId::proportional(11.5),
                    t.text3,
                );
                right = count.left() - 6.0;
                if row.shared {
                    let r = ui.painter().text(
                        pos2(right, y),
                        Align2::RIGHT_CENTER,
                        format!("×{}", row.uses),
                        FontId::proportional(11.0),
                        t.text3,
                    );
                    right = r.left() - 6.0;
                }
                let text_rect =
                    Rect::from_min_max(pos2(x + 38.0, rect.top()), pos2(right, rect.bottom()));
                let galley = ui.painter().layout(
                    row.name.clone(),
                    FontId::proportional(12.5),
                    if dim { t.text3 } else { t.text1 },
                    f32::INFINITY,
                );
                ui.painter().with_clip_rect(text_rect).galley(
                    pos2(text_rect.left(), y - galley.size().y / 2.0),
                    galley,
                    t.text1,
                );
                let in_submodel = !app.doc.session().focus_path().is_empty();
                let is_root = row.def.is_empty() && row.depth == 0 && !row.unused;
                if resp.double_clicked()
                    && !row.unused
                    && (!row.def.is_empty() || (is_root && in_submodel))
                {
                    dbl_clicked = Some(i);
                } else if resp.clicked() {
                    clicked = Some((i, ui.input(|inp| inp.modifiers)));
                }
                let def = row.def.clone();
                let playable = row.pieces > 0 && !row.unused;
                let has_parts = row.pieces > 0;
                if !def.is_empty() {
                    resp.context_menu(|ui| {
                        use super::menu;
                        menu::prepare(ui);
                        if menu::item(ui, &t, Some(Icon::Layers), "Open", None, !row.unused) {
                            dbl_clicked = Some(i);
                        }
                        if menu::item(ui, &t, Some(Icon::Play), "Play Its Build", None, playable) {
                            row_action = Some(RowAction::Play(i));
                        }
                        if menu::item(
                            ui,
                            &t,
                            Some(Icon::Stage),
                            "Lay Out Its Parts",
                            None,
                            playable,
                        ) {
                            row_action = Some(RowAction::LayOut(i));
                        }
                        if menu::item(
                            ui,
                            &t,
                            Some(Icon::Sliders),
                            "Build Settings…",
                            None,
                            playable && app.transport.lanes.is_some(),
                        ) {
                            row_action = Some(RowAction::BuildSettings(i));
                        }
                        menu::separator(ui, &t);
                        if menu::item(ui, &t, None, "Rename…", None, true) {
                            row_action = Some(RowAction::Rename(def.clone()));
                        }
                        if menu::item(ui, &t, Some(Icon::Import), "Import Model Into…", None, true)
                        {
                            row_action = Some(RowAction::ImportInto(def.clone()));
                        }
                        menu::submenu(ui, &t, Some(Icon::Up), "Export", |ui| {
                            if menu::item(ui, &t, Some(Icon::Vid), "Video…", None, has_parts) {
                                video = Some(row.id.clone());
                            }
                            if menu::item(ui, &t, Some(Icon::File), "Project…", None, has_parts) {
                                exported =
                                    Some((crate::FileExport::SubmodelProject, Some(def.clone())));
                            }
                            if menu::item(ui, &t, Some(Icon::Up), "LDraw…", None, has_parts) {
                                exported =
                                    Some((crate::FileExport::SubmodelLdraw, Some(def.clone())));
                            }
                        });
                        menu::separator(ui, &t);
                        let used = !row.unused;
                        let r = ui.add_enabled_ui(!used, |ui| {
                            menu::item_destructive(
                                ui,
                                &t,
                                Some(Icon::Close),
                                "Delete Submodel",
                                !used,
                            )
                        });
                        if used {
                            r.response.on_disabled_hover_text(
                                "Still used in the model. Extract or delete its uses first.",
                            );
                        } else if r.inner {
                            row_action = Some(RowAction::Delete(def.clone()));
                        }
                    });
                } else if is_root {
                    let laid_out = app.transport.step_preview.is_some() && !in_submodel;
                    resp.context_menu(|ui| {
                        use super::menu;
                        menu::prepare(ui);
                        if in_submodel && menu::item(ui, &t, Some(Icon::Brick), "Open", None, true)
                        {
                            dbl_clicked = Some(i);
                        }
                        if menu::item(ui, &t, Some(Icon::Play), "Play Its Build", None, playable) {
                            row_action = Some(RowAction::Play(i));
                        }
                        if menu::item(
                            ui,
                            &t,
                            Some(Icon::Stage),
                            "Lay Out Its Parts",
                            None,
                            playable,
                        ) {
                            row_action = Some(RowAction::LayOut(i));
                        }
                        if laid_out
                            && menu::item(ui, &t, Some(Icon::Eye), "Show Assembled", None, true)
                        {
                            row_action = Some(RowAction::ShowAssembled);
                        }
                        menu::separator(ui, &t);
                        if menu::item(ui, &t, Some(Icon::Import), "Import Model Into…", None, true)
                        {
                            row_action = Some(RowAction::ImportInto(String::new()));
                        }
                        menu::submenu(ui, &t, Some(Icon::Up), "Export", |ui| {
                            if menu::item(ui, &t, Some(Icon::Vid), "Video…", None, has_parts) {
                                export_main_video = true;
                            }
                            if menu::item(ui, &t, Some(Icon::Up), "LDraw…", None, has_parts) {
                                exported = Some((crate::FileExport::Ldraw, None));
                            }
                        });
                    });
                }
            }
        });
    if let Some(i) = dbl_clicked {
        let path = focus_path(app, i);
        app.focus_submodel(&path);
    } else if let Some(i) = toggled {
        let id = app.tree.rows[i].id.clone();
        if !app.tree.open.remove(&id) {
            app.tree.open.insert(id);
        }
    } else if let Some((i, m)) = clicked {
        let pieces = app.tree.pieces_of(app.doc.session(), i).to_vec();
        app.doc.session().select(&pieces, mode(m));
    }
    if export_main_video {
        super::export_movie::open(app, Vec::new());
    } else if let Some(id) = video {
        let selected = selected_submodel_rows(app, &selection);
        // Swift: the selected rows when the clicked row is one of them, else just that row.
        let ids = if selected.contains(&id) {
            selected
        } else {
            vec![id]
        };
        let targets = bm::export::submodel_video_targets(app.doc.session(), Some(&ids));
        if !targets.is_empty() {
            super::export_movie::open(app, targets);
        }
    }
    if let Some((kind, def)) = exported {
        app.export_bytes(kind, def.as_deref());
    }
    match row_action {
        Some(RowAction::Play(i)) => {
            let path = focus_path(app, i);
            app.play_submodel_build(&path);
        }
        Some(RowAction::LayOut(i)) => {
            let path = focus_path(app, i);
            app.lay_out_submodel(&path);
        }
        Some(RowAction::BuildSettings(i)) => {
            let mut want = app.tree.pieces_of(app.doc.session(), i).to_vec();
            want.sort_unstable();
            let path = focus_path(app, i);
            let matched = app.transport.lanes.as_ref().and_then(|lanes| {
                lanes
                    .submodels
                    .iter()
                    .filter(|g| g.from_file)
                    .filter(|g| {
                        let mut have: Vec<u32> = g
                            .pieces
                            .iter()
                            .map(|&p| app.transport.current_piece(p))
                            .collect();
                        have.sort_unstable();
                        have == want
                    })
                    .max_by_key(|g| g.scheduled)
                    .or_else(|| {
                        lanes
                            .submodels
                            .iter()
                            .filter(|g| g.from_file && g.path == path)
                            .max_by_key(|g| g.scheduled)
                    })
                    .cloned()
            });
            if let Some(group) = matched {
                super::side_build_panel::open(app, &group);
            }
        }
        Some(RowAction::ShowAssembled) => {
            if let Some(vp) = app.doc.viewport() {
                app.transport.rest(vp);
                vp.set_orthographic(false);
                vp.fit_all();
            } else {
                app.transport.focused_step = None;
                app.transport.step_preview = None;
            }
        }
        Some(RowAction::Rename(def)) => {
            app.naming = Some(super::naming::Naming::new(
                super::naming::NameFor::Rename(def.clone()),
                def,
                Vec::new(),
            ));
        }
        Some(RowAction::ImportInto(def)) => app.import_model_dialog(def),
        Some(RowAction::Delete(def)) => {
            let c = app.doc.session().delete_submodel(&def);
            app.edited(c);
        }
        None => {}
    }
    app.tree.last_show = t0.elapsed();
}
