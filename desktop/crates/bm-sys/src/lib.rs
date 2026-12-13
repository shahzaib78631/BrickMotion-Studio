//! Raw declarations for desktop/bmffi/include/bmffi.h, kept in step by hand; the `bm` crate's
//! `header_and_rust_decls_agree` test checks every name.
#![allow(non_camel_case_types)]

use std::ffi::c_char;

#[repr(C)]
pub struct BmSession {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmViewport {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmString {
    pub ptr: *mut c_char,
    pub len: usize,
}

#[repr(C)]
pub struct BmOpenResult {
    pub ok: bool,
    pub error: BmString,
    pub warnings: BmString,
}

pub type BmViewPreset = u32;
pub const BM_VIEW_FRONT: BmViewPreset = 0;
pub const BM_VIEW_BACK: BmViewPreset = 1;
pub const BM_VIEW_RIGHT: BmViewPreset = 2;
pub const BM_VIEW_LEFT: BmViewPreset = 3;
pub const BM_VIEW_TOP: BmViewPreset = 4;
pub const BM_VIEW_BOTTOM: BmViewPreset = 5;

pub type BmSelectMode = u32;
pub const BM_SELECT_REPLACE: BmSelectMode = 0;
pub const BM_SELECT_ADD: BmSelectMode = 1;
pub const BM_SELECT_TOGGLE: BmSelectMode = 2;

pub const BM_NO_PIECE: u32 = u32::MAX;

#[repr(C)]
pub struct BmChange {
    pub structure: bool,
    pub version: u64,
    pub refused: BmString,
}

#[repr(C)]
pub struct BmOutline {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmSnapshot {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmColors {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmOutlineRow {
    pub id: *const c_char,
    pub def: *const c_char,
    pub name: *const c_char,
    pub group: *const c_char,
    pub depth: i32,
    pub parent: i32,
    pub pieces: usize,
    pub uses: usize,
    pub shared: bool,
    pub unused: bool,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmSnapshotInfo {
    pub version: u64,
    pub pieces: usize,
    pub selected: usize,
    pub hidden: usize,
    pub dirty: bool,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmPieceInfo {
    pub piece: u32,
    pub part: *const c_char,
    pub description: *const c_char,
    pub color_name: *const c_char,
    pub submodel_path: *const c_char,
    pub color: i32,
    pub step: i32,
    pub in_shared_submodel: bool,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmColor {
    pub code: i32,
    pub name: *const c_char,
    pub rgb: u32,
    pub alpha: f32,
    pub group: i32,
}

#[repr(C)]
#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct BmVec2 {
    pub x: f64,
    pub y: f64,
}

#[repr(C)]
#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct BmVec3 {
    pub x: f64,
    pub y: f64,
    pub z: f64,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BmMat3 {
    pub m: [f64; 9],
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BmCamera {
    pub yaw: f64,
    pub pitch: f64,
    pub distance: f64,
    pub target: BmVec3,
    pub orthographic: bool,
    pub vertical_fov: f64,
}

pub type BmArrow = u32;
pub const BM_ARROW_LEFT: BmArrow = 0;
pub const BM_ARROW_RIGHT: BmArrow = 1;
pub const BM_ARROW_UP: BmArrow = 2;
pub const BM_ARROW_DOWN: BmArrow = 3;

pub type BmGizmoKind = u32;
pub const BM_GIZMO_MOVE: BmGizmoKind = 1;
pub const BM_GIZMO_ROTATE: BmGizmoKind = 2;

pub type BmHandle = u32;
pub const BM_HANDLE_NONE: BmHandle = 0;
pub const BM_HANDLE_X: BmHandle = 1;
pub const BM_HANDLE_Y: BmHandle = 2;
pub const BM_HANDLE_Z: BmHandle = 3;
pub const BM_HANDLE_XY: BmHandle = 4;
pub const BM_HANDLE_YZ: BmHandle = 5;
pub const BM_HANDLE_XZ: BmHandle = 6;
pub const BM_HANDLE_VIEW: BmHandle = 7;

#[repr(C)]
pub struct BmGizmo {
    _private: [u8; 0],
}

#[repr(C)]
pub struct BmParts {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmPartMatch {
    pub name: *const c_char,
    pub description: *const c_char,
    pub category: *const c_char,
}

#[repr(C)]
pub struct BmStrings {
    _private: [u8; 0],
}

#[repr(C)]
pub struct BmPartPreview {
    _private: [u8; 0],
}

#[repr(C)]
pub struct BmPicture {
    _private: [u8; 0],
}

pub type BmPlacementState = u32;
pub const BM_PLACE_INACTIVE: BmPlacementState = 0;
pub const BM_PLACE_PREPARING: BmPlacementState = 1;
pub const BM_PLACE_FREE: BmPlacementState = 2;
pub const BM_PLACE_SNAPPED: BmPlacementState = 3;
pub const BM_PLACE_REFERENCE: BmPlacementState = 4;
pub const BM_PLACE_BLOCKED: BmPlacementState = 5;
pub const BM_PLACE_UNAVAILABLE: BmPlacementState = 6;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmPlacementInput {
    pub part: *const c_char,
    pub color: i32,
    pub grip: i32,
    pub turns: i32,
    pub mirrored: bool,
    pub snap: bool,
    pub reference: bool,
    pub collision: bool,
    pub anchor: u32,
    pub grab: BmVec2,
    pub selection: *const u32,
    pub selection_len: usize,
}

#[repr(C)]
pub struct BmPlacementPreview {
    pub state: BmPlacementState,
    pub rotation: BmMat3,
    pub position: BmVec3,
    pub contact: BmVec3,
    pub grip: u32,
    pub grip_count: u32,
    pub generation: u64,
    pub version: u64,
    pub request: u64,
    pub reason: BmString,
}

#[repr(C)]
pub struct BmSteps {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmStepRow {
    pub index: usize,
    pub title: *const c_char,
    pub notes: *const c_char,
    pub pause_after: f64,
    pub pin_order: bool,
    pub automatic: bool,
    pub items: usize,
    pub pieces: usize,
    pub submodels: usize,
}

#[repr(C)]
pub struct BmItems {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmItemRow {
    pub item: u64,
    pub name: *const c_char,
    pub description: *const c_char,
    pub color_name: *const c_char,
    pub group: *const c_char,
    pub color: i32,
    pub submodel: bool,
    pub step: usize,
    pub index: usize,
    pub pieces: usize,
}

pub type BmPlanState = u32;
pub const BM_PLAN_IDLE: BmPlanState = 0;
pub const BM_PLAN_PLANNING: BmPlanState = 1;
pub const BM_PLAN_READY: BmPlanState = 2;
pub const BM_PLAN_FAILED: BmPlanState = 3;

pub type BmPlanStage = u32;
pub const BM_STAGE_WAITING: BmPlanStage = 0;
pub const BM_STAGE_SOLVING: BmPlanStage = 1;
pub const BM_STAGE_CHECKING_FLIGHTS: BmPlanStage = 2;
pub const BM_STAGE_PREPARING: BmPlanStage = 3;
pub const BM_STAGE_STANDARD_PREVIEW: BmPlanStage = 4;

pub type BmAssemblyPreview = u32;
pub const BM_PREVIEW_ASSEMBLED: BmAssemblyPreview = 0;
pub const BM_PREVIEW_SEPARATED: BmAssemblyPreview = 1;
pub const BM_PREVIEW_LAID_OUT: BmAssemblyPreview = 2;
pub const BM_PREVIEW_EXPLODED: BmAssemblyPreview = 3;

pub type BmSegment = u32;
pub const BM_SEGMENT_INTRO: BmSegment = 0;
pub const BM_SEGMENT_BUILD: BmSegment = 1;
pub const BM_SEGMENT_HERO: BmSegment = 2;

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmPlaybackState {
    pub seconds: f64,
    pub duration: f64,
    pub playing: bool,
    pub waiting_to_play: bool,
    pub at_rest: bool,
    pub stale: bool,
    pub plan: BmPlanState,
    pub version: u64,
    pub stage: BmPlanStage,
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmViewportPreferences {
    pub edges: bool,
    pub floor: bool,
    pub shadows: bool,
    pub ambient_occlusion: bool,
    pub auto_plan: bool,
    pub scene_backdrop: bool,
}

#[repr(C)]
pub struct BmTimeline {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmTimelineInfo {
    pub version: u64,
    pub duration: f64,
    pub fps: f64,
    pub build_start: f64,
    pub build_end: f64,
    pub planning_ms: f64,
    pub standard_preview: bool,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmFlightRow {
    pub piece: u32,
    pub step: i32,
    pub depth: i32,
    pub color: i32,
    pub start: f64,
    pub end: f64,
    pub name: *const c_char,
    pub flag: *const c_char,
    pub blocker: *const c_char,
    pub independent: bool,
}

#[repr(C)]
pub struct BmLanes {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmLaneRun {
    pub id: usize,
    pub step: i32,
    pub start: f64,
    pub end: f64,
    pub next: f64,
}

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmLaneStep {
    pub step: i32,
    pub start: f64,
    pub end: f64,
    pub pause_end: f64,
    pub flights: usize,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmLaneSubmodel {
    pub scheduled: bool,
    pub flight: i32,
    pub item: u64,
    pub depth: i32,
    pub start: f64,
    pub end: f64,
    pub attach: f64,
    pub has_attach: bool,
    pub name: *const c_char,
    pub pieces: usize,
    pub reason: *const c_char,
    pub choice: u8,
    pub joined: u8,
    pub from_file: bool,
    pub custom: bool,
    pub adjustable: bool,
    pub needed: bool,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BmTimelineView {
    pub zoom: f64,
    pub offset: f64,
    pub viewport_width: f64,
    pub lead_inset: f64,
    pub trail_inset: f64,
}

pub type BmBuildOrder = u32;
pub const BM_ORDER_TAKE_APART: BmBuildOrder = 0;
pub const BM_ORDER_BOTTOM_UP: BmBuildOrder = 1;

pub type BmFlightShape = u32;
pub const BM_FLIGHT_AUTOMATIC: BmFlightShape = 0;
pub const BM_FLIGHT_WEB: BmFlightShape = 1;
pub const BM_FLIGHT_ARC: BmFlightShape = 2;

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BmBuildSettings {
    pub standard_planner: bool,
    pub order: BmBuildOrder,
    pub flight: BmFlightShape,
    pub clean_grown_units: bool,
    pub animate_flagged: bool,
    pub pieces_per_second: f64,
    pub gap: f64,
    pub step_pause: f64,
    pub clearance: f64,
    pub corner: f64,
    pub video_seconds: f64,
    pub join_at_model: bool,
    pub pauses_off: bool,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmStagingSettings {
    pub layout: *const c_char,
    pub group: *const c_char,
    pub sides: *const c_char,
    pub match_: *const c_char,
    pub aspect: f64,
}

#[repr(C)]
pub struct BmAssemblyPlanes {
    _private: [u8; 0],
}

#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmAssemblySpot {
    pub x: f64,
    pub z: f64,
    pub angle: f64,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmAssemblyPlaneRow {
    pub item: u64,
    pub model: *const c_char,
    pub item_id: *const c_char,
    pub submodel: *const c_char,
    pub path: *const c_char,
    pub label: *const c_char,
    pub depth: i32,
    pub main: bool,
    pub placed: bool,
    pub spot: BmAssemblySpot,
    pub display: BmAssemblySpot,
    pub has_display: bool,
    pub raw_min: BmVec3,
    pub raw_max: BmVec3,
    pub floor_y: f64,
    pub warning: *const c_char,
}

pub type BmSnapSource = u32;
pub const BM_SNAP_PHYSICAL: BmSnapSource = 0;
pub const BM_SNAP_RECORDED: BmSnapSource = 1;
pub const BM_SNAP_SYNTHESISED: BmSnapSource = 2;

pub type BmSnapLibrary = u32;
pub const BM_SNAP_ALL: BmSnapLibrary = 0;
pub const BM_SNAP_FREESOUND: BmSnapLibrary = 1;
pub const BM_SNAP_OPENGAMEART: BmSnapLibrary = 2;

pub type BmSnapExample = u32;
pub const BM_SNAP_PLATE: BmSnapExample = 0;
pub const BM_SNAP_BRICK: BmSnapExample = 1;
pub const BM_SNAP_PIN: BmSnapExample = 2;

#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmHeroSettings {
    pub move_: bool,
    pub turn_model: bool,
    pub frame: bool,
    pub degrees: f64,
    pub elevation: f64,
    pub margin: f64,
    pub repeat: f64,
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BmSnapMix {
    pub enabled: bool,
    pub source: BmSnapSource,
    pub library: BmSnapLibrary,
    pub volume: f64,
    pub room: f64,
    pub stereo: f64,
    pub click: f64,
    pub brightness: f64,
    pub thump: f64,
    pub thump_pitch: f64,
    pub thump_length: f64,
    pub pitch: f64,
    pub variation: f64,
    pub size_pitch: bool,
    pub size_match: bool,
    pub together: i32,
}

// ---- Keyframes (keys.cpp) ----
#[repr(C)]
pub struct BmKeyObjects {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmFlightPath {
    _private: [u8; 0],
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmKeyframe {
    pub channel: i32,
    pub frame: i32,
    pub value: f64,
    pub interpolation: i32,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmKeyScene {
    pub fps: i32,
    pub first: i32,
    pub last: i32,
    pub build_linked: bool,
    pub build_start: i32,
    pub build_speed: f64,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmKeyRowPick {
    pub piece: u32,
    pub frame: i32,
    pub submodel: bool,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmFlightPathPoint {
    pub frame: i32,
    pub at: BmVec3,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmFlightPose {
    pub position: BmVec3,
    pub qx: f64,
    pub qy: f64,
    pub qz: f64,
    pub qw: f64,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmKeyObjectRow {
    pub piece: u32,
    pub submodel: bool,
    pub name: *const c_char,
    pub baked: bool,
    pub keyed: bool,
    pub keys: usize,
    pub members: usize,
    pub markers: usize,
}

// ---- Camera (camera.cpp) ----
#[repr(C)]
pub struct BmCameraKeys {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmCameraMoves {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmCameraPresets {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmSceneCameras {
    _private: [u8; 0],
}
pub const BM_CLOCK_BUILD: i32 = 0;
pub const BM_CLOCK_TIMELINE: i32 = 1;
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmSceneCamera {
    pub id: *const c_char,
    pub name: *const c_char,
    pub position: BmVec3,
    pub target: BmVec3,
    pub field_of_view: f64,
    pub near_clip: f64,
    pub far_clip: f64,
    pub orthographic: bool,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmCameraKey {
    pub id: *const c_char,
    pub seconds: f64,
    pub target: *const c_char,
    pub preset: *const c_char,
    pub azimuth: f64,
    pub elevation: f64,
    pub lens_mm: f64,
    pub fitted: bool,
    pub user: bool,
    pub margin: f64,
    pub distance: f64,
    pub roll: f64,
    pub focus_target: bool,
    pub focus: f64,
    pub blur: f64,
    pub point: BmVec3,
    pub eye: BmVec3,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmCameraMove {
    pub from: *const c_char,
    pub to: *const c_char,
    pub preset: *const c_char,
    pub user: bool,
    pub cut: bool,
    pub flow_through: bool,
    pub curve: *const c_char,
    pub strength: f64,
    pub straight: bool,
    pub orbit: *const c_char,
    pub extra_turns: i32,
    pub overshoot: f64,
    pub motion_blur: f64,
    pub shake: f64,
    pub shake_frequency: f64,
    pub turn_last: f64,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmCameraPreset {
    pub id: *const c_char,
    pub label: *const c_char,
    pub hint: *const c_char,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmCameraClockInfo {
    pub clock: i32,
    pub fps: f64,
    pub duration: f64,
    pub ready: bool,
}

// ---- Motion, bake, audit and joints (motion.cpp) ----
#[repr(C)]
pub struct BmFlightBake {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmMotionAudit {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmMotionReport {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmInspection {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmJoints {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmJointEdit {
    _private: [u8; 0],
}
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BmMotionFields {
    pub time: f64,
    pub landing: f64,
    pub hover: f64,
    pub ease: i32,
}
#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct BmSideBuild {
    pub has_spot: bool,
    pub x: f64,
    pub z: f64,
    pub angle: f64,
    pub front: f64,
    pub motion: BmMotionFields,
}
#[repr(C)]
pub struct BmFlightBakeResult {
    pub flights: i32,
    pub keys: i32,
    pub error: BmString,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct BmMotionContact {
    pub a: u32,
    pub b: u32,
    pub first_frame: i32,
    pub last_frame: i32,
    pub part: *const c_char,
    pub blocker: *const c_char,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmJointRow {
    pub a: u32,
    pub b: u32,
    pub kind: i32,
    pub point: BmVec3,
    pub axis: BmVec3,
    pub release: BmVec3,
    pub angle: f64,
    pub clearance: f64,
    pub mate_count: usize,
}

// ---- Look, file exports, export options, recorder (export.cpp, recorder.mm) ----
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmRenderLook {
    pub scene: *const c_char,
    pub shading: i32,
    pub edges: bool,
    pub shadows: bool,
    pub ambient_occlusion: bool,
    pub floor: bool,
    pub raytraced_glass: bool,
    pub world_gi_occlusion: bool,
    pub lights_follow_camera: bool,
    pub path_samples: i32,
    pub smooth_curves: bool,
    pub rounded_edges: bool,
    pub soft_stud_roots: bool,
    pub stud_logos: bool,
}
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmScenePreset {
    pub id: *const c_char,
    pub label: *const c_char,
    pub hint: *const c_char,
    pub collection: i32,
    pub background: BmVec3,
    pub floor: bool,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct BmFrameSize {
    pub width: i32,
    pub height: i32,
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmViewAngles {
    pub present: bool,
    pub yaw_deg: f64,
    pub pitch_deg: f64,
    pub fov_deg: f64,
    pub orthographic: bool,
    pub framed: bool,
    pub target: [f64; 3],
    pub distance: f64,
}
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmMovieChoice {
    pub source: i32,
    pub shape: i32,
    pub resolution: i32,
    pub quality: i32,
    pub fps: i32,
    pub turntable_seconds: i32,
    pub camera: i32,
    pub scene_camera_id: *const c_char,
    pub snap_audio: bool,
    pub standard_preview: bool,
    pub full_trace: bool,
    pub angles: BmViewAngles,
    pub model_path: *const *const c_char,
    pub model_path_len: usize,
    pub logo: *const c_char,
    pub logo_corner: i32,
    pub device: i32,
}
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmStillChoice {
    pub shape: i32,
    pub large: bool,
    pub samples: i32,
    pub viewport_angle: bool,
    pub angles: BmViewAngles,
}
#[repr(C)]
pub struct BmScenes {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmVideoTargets {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmRecorder {
    _private: [u8; 0],
}
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmLoosePiece {
    pub piece: u32,
    pub onto: u32,
    pub rotation: BmMat3,
    pub position: BmVec3,
    pub offset: f64,
    pub angle: f64,
    pub safe: bool,
}
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmHabitFit {
    pub color: i32,
    pub rotation: BmMat3,
    pub position: BmVec3,
    pub models: u32,
    pub total: u32,
    pub links: u32,
}
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct BmPieceMove {
    pub piece: u32,
    pub rotation: BmMat3,
    pub position: BmVec3,
}
#[repr(C)]
pub struct BmModelChecks {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmLoosePieces {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmHabitFits {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmFittingParts {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmInventory {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmInventoryReport {
    _private: [u8; 0],
}
#[repr(C)]
pub struct BmModelImport {
    _private: [u8; 0],
}

#[repr(C)]
pub struct BmJointInfoHandle {
    _private: [u8; 0],
}
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct BmJointInfo {
    pub kind: i32,
    pub pivot: BmVec3,
    pub axis: BmVec3,
    pub can_turn: bool,
    pub can_slide: bool,
    pub full_turn: bool,
    pub min_deg: f64,
    pub max_deg: f64,
    pub min_slide: f64,
    pub max_slide: f64,
}

unsafe extern "C" {
    pub fn bm_string_free(s: BmString);
    pub fn bm_ldraw_directory() -> BmString;
    pub fn bm_engine_version() -> BmString;

    pub fn bm_session_new() -> *mut BmSession;
    pub fn bm_session_free(s: *mut BmSession);
    pub fn bm_session_open(s: *mut BmSession, utf8_path: *const c_char) -> BmOpenResult;
    pub fn bm_open_result_free(r: BmOpenResult);
    pub fn bm_session_title(s: *const BmSession) -> BmString;
    pub fn bm_session_piece_count(s: *const BmSession) -> usize;
    pub fn bm_session_generation(s: *const BmSession) -> u64;
    pub fn bm_session_select(s: *mut BmSession, pieces: *const u32, n: usize, mode: BmSelectMode);
    pub fn bm_session_selection(s: *const BmSession, out: *mut u32, cap: usize) -> usize;

    pub fn bm_viewport_new(s: *mut BmSession) -> *mut BmViewport;
    pub fn bm_metal_available() -> bool;
    pub fn bm_viewport_free(v: *mut BmViewport);
    pub fn bm_viewport_ok(v: *const BmViewport) -> bool;
    pub fn bm_viewport_resize(v: *mut BmViewport, px_w: i32, px_h: i32, scale: f64);
    pub fn bm_viewport_draw(v: *mut BmViewport) -> bool;
    pub fn bm_viewport_needs_draw(v: *const BmViewport) -> bool;
    pub fn bm_viewport_readback(
        v: *mut BmViewport,
        rgba: *mut u8,
        cap: usize,
        w: *mut i32,
        h: *mut i32,
    ) -> bool;
    pub fn bm_viewport_orbit(v: *mut BmViewport, dx_pt: f64, dy_pt: f64);
    pub fn bm_viewport_pan(v: *mut BmViewport, dx_pt: f64, dy_pt: f64);
    pub fn bm_viewport_zoom_toward(v: *mut BmViewport, factor: f64, x_pt: f64, y_pt: f64);
    pub fn bm_viewport_fit_all(v: *mut BmViewport);
    pub fn bm_viewport_view(v: *mut BmViewport, preset: BmViewPreset);
    pub fn bm_viewport_set_background(v: *mut BmViewport, r: f64, g: f64, b: f64);
    pub fn bm_viewport_set_orthographic(v: *mut BmViewport, on: bool);
    pub fn bm_viewport_pick(v: *mut BmViewport, x_pt: f64, y_pt: f64) -> u32;
    pub fn bm_viewport_marquee(
        v: *mut BmViewport,
        x0: f64,
        y0: f64,
        x1: f64,
        y1: f64,
        touching: bool,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_viewport_frame_selection(v: *mut BmViewport);

    pub fn bm_change_free(c: BmChange);
    pub fn bm_session_new_blank(s: *mut BmSession) -> BmOpenResult;
    pub fn bm_session_project_bytes(s: *const BmSession) -> BmString;
    pub fn bm_session_imported(s: *const BmSession) -> bool;
    pub fn bm_session_dirty(s: *const BmSession) -> bool;
    pub fn bm_session_mark_saved(s: *mut BmSession);
    pub fn bm_session_version(s: *const BmSession) -> u64;
    pub fn bm_session_structure_version(s: *const BmSession) -> u64;
    pub fn bm_session_can_undo(s: *const BmSession) -> bool;
    pub fn bm_session_can_redo(s: *const BmSession) -> bool;
    pub fn bm_session_undo_name(s: *const BmSession) -> BmString;
    pub fn bm_session_redo_name(s: *const BmSession) -> BmString;
    pub fn bm_session_undo(s: *mut BmSession) -> BmChange;
    pub fn bm_session_redo(s: *mut BmSession) -> BmChange;
    pub fn bm_session_remove(s: *mut BmSession, pieces: *const u32, n: usize) -> BmChange;
    pub fn bm_session_select_all(s: *mut BmSession);
    pub fn bm_session_select_none(s: *mut BmSession);
    pub fn bm_session_hide(s: *mut BmSession, pieces: *const u32, n: usize);
    pub fn bm_session_show_all(s: *mut BmSession);
    pub fn bm_session_pieces_of_row(
        s: *const BmSession,
        outline_id: *const c_char,
        out: *mut u32,
        cap: usize,
    ) -> usize;

    pub fn bm_session_outline(s: *const BmSession) -> *mut BmOutline;
    pub fn bm_outline_len(o: *const BmOutline) -> usize;
    pub fn bm_outline_row(o: *const BmOutline, i: usize) -> BmOutlineRow;
    pub fn bm_outline_free(o: *mut BmOutline);
    pub fn bm_session_snapshot(s: *const BmSession) -> *mut BmSnapshot;
    pub fn bm_snapshot_info(s: *const BmSnapshot) -> BmSnapshotInfo;
    pub fn bm_snapshot_piece_len(s: *const BmSnapshot) -> usize;
    pub fn bm_snapshot_piece(s: *const BmSnapshot, i: usize) -> BmPieceInfo;
    pub fn bm_snapshot_free(s: *mut BmSnapshot);
    pub fn bm_colors(s: *const BmSession) -> *mut BmColors;
    pub fn bm_colors_len(c: *const BmColors) -> usize;
    pub fn bm_colors_at(c: *const BmColors, i: usize) -> BmColor;
    pub fn bm_colors_free(c: *mut BmColors);
    pub fn bm_struct_size(name: *const c_char) -> usize;

    pub fn bm_session_move(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        delta: BmVec3,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_rotate(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        axis: BmVec3,
        degrees: f64,
        pivot: BmVec3,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_recolor(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        code: i32,
    ) -> BmChange;
    pub fn bm_session_duplicate(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        offset: BmVec3,
    ) -> BmChange;
    pub fn bm_session_replace_part(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        part: *const c_char,
    ) -> BmChange;
    pub fn bm_session_end_gesture(s: *mut BmSession);
    pub fn bm_session_axes_of(s: *const BmSession, piece: u32) -> BmMat3;
    pub fn bm_session_copy(s: *const BmSession, pieces: *const u32, n: usize) -> BmString;
    pub fn bm_session_paste(
        s: *mut BmSession,
        ldraw_text: *const c_char,
        offset: BmVec3,
    ) -> BmChange;
    pub fn bm_session_paste_posed(
        s: *mut BmSession,
        ldraw_text: *const c_char,
        rotation: BmMat3,
        position: BmVec3,
    ) -> BmChange;
    pub fn bm_viewport_camera(v: *const BmViewport) -> BmCamera;
    pub fn bm_viewport_shot_camera(v: *const BmViewport) -> BmCamera;
    pub fn bm_viewport_selection_center(v: *mut BmViewport) -> BmVec3;
    pub fn bm_arrow_axis(camera: BmCamera, arrow: BmArrow) -> BmVec3;

    pub fn bm_gizmo_shape(
        camera: BmCamera,
        view_points: BmVec2,
        origin: BmVec3,
        axes: BmMat3,
        kind: BmGizmoKind,
    ) -> *mut BmGizmo;
    pub fn bm_gizmo_free(g: *mut BmGizmo);
    pub fn bm_gizmo_line_len(g: *const BmGizmo) -> usize;
    pub fn bm_gizmo_line(
        g: *const BmGizmo,
        i: usize,
        a: *mut BmVec2,
        b: *mut BmVec2,
        h: *mut BmHandle,
    );
    pub fn bm_gizmo_ring_len(g: *const BmGizmo) -> usize;
    pub fn bm_gizmo_ring_handle(g: *const BmGizmo, i: usize) -> BmHandle;
    pub fn bm_gizmo_ring(g: *const BmGizmo, i: usize, out: *mut BmVec2, cap: usize) -> usize;
    pub fn bm_gizmo_hit(g: *const BmGizmo, point: BmVec2, tolerance: f64) -> BmHandle;
    pub fn bm_handle_axis(camera: BmCamera, axes: BmMat3, handle: BmHandle) -> BmVec3;
    pub fn bm_drag_move(
        camera: BmCamera,
        view: BmVec2,
        origin: BmVec3,
        axes: BmMat3,
        handle: BmHandle,
        a: BmVec2,
        b: BmVec2,
        snap: BmVec3,
    ) -> BmVec3;
    pub fn bm_drag_rotate(
        camera: BmCamera,
        view: BmVec2,
        origin: BmVec3,
        axes: BmMat3,
        handle: BmHandle,
        a: BmVec2,
        b: BmVec2,
        free: bool,
    ) -> f64;
    pub fn bm_project_point(camera: BmCamera, view: BmVec2, p: BmVec3, out: *mut BmVec2) -> bool;

    pub fn bm_library_parts(
        query: *const c_char,
        category: *const c_char,
        limit: usize,
    ) -> *mut BmParts;
    pub fn bm_common_parts() -> *mut BmParts;
    pub fn bm_parts_len(p: *const BmParts) -> usize;
    pub fn bm_parts_at(p: *const BmParts, i: usize) -> BmPartMatch;
    pub fn bm_parts_free(p: *mut BmParts);
    pub fn bm_part_categories() -> *mut BmStrings;
    pub fn bm_strings_len(s: *const BmStrings) -> usize;
    pub fn bm_strings_at(s: *const BmStrings, i: usize) -> *const c_char;
    pub fn bm_strings_free(s: *mut BmStrings);
    pub fn bm_part_preview_new() -> *mut BmPartPreview;
    pub fn bm_part_preview_free(p: *mut BmPartPreview);
    pub fn bm_part_preview_render(
        p: *mut BmPartPreview,
        part: *const c_char,
        color: i32,
        dark: bool,
    ) -> *mut BmPicture;
    pub fn bm_picture_info(p: *const BmPicture, w: *mut i32, h: *mut i32);
    pub fn bm_picture_rgba(p: *const BmPicture) -> *const u8;
    pub fn bm_picture_free(p: *mut BmPicture);

    pub fn bm_placement_preview_free(p: BmPlacementPreview);
    pub fn bm_viewport_preview_part(
        v: *mut BmViewport,
        input: *const BmPlacementInput,
        point: BmVec2,
    ) -> u64;
    pub fn bm_viewport_placement_preview(v: *const BmViewport) -> BmPlacementPreview;
    pub fn bm_viewport_clear_placement_preview(v: *mut BmViewport);
    pub fn bm_viewport_show_rest(v: *mut BmViewport);
    pub fn bm_session_place_part(
        s: *mut BmSession,
        part: *const c_char,
        color: i32,
        rotation: BmMat3,
        position: BmVec3,
        step: i32,
        before: i32,
        generation: u64,
        version: u64,
    ) -> BmChange;

    pub fn bm_session_steps(s: *const BmSession) -> *mut BmSteps;
    pub fn bm_steps_len(st: *const BmSteps) -> usize;
    pub fn bm_steps_at(st: *const BmSteps, i: usize) -> BmStepRow;
    pub fn bm_steps_free(st: *mut BmSteps);
    pub fn bm_session_step_items(s: *const BmSession, step: usize) -> *mut BmItems;
    pub fn bm_items_len(it: *const BmItems) -> usize;
    pub fn bm_items_at(it: *const BmItems, i: usize) -> BmItemRow;
    pub fn bm_item_pieces(it: *const BmItems, i: usize, out: *mut u32, cap: usize) -> usize;
    pub fn bm_items_free(it: *mut BmItems);
    pub fn bm_session_pieces_of_step(
        s: *const BmSession,
        step: usize,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_session_insert_step(s: *mut BmSession, at: usize) -> BmChange;
    pub fn bm_session_delete_step(s: *mut BmSession, at: usize) -> BmChange;
    pub fn bm_session_move_step(s: *mut BmSession, from: usize, to: usize) -> BmChange;
    pub fn bm_session_split_step(
        s: *mut BmSession,
        at: usize,
        pieces: *const u32,
        n: usize,
    ) -> BmChange;
    pub fn bm_session_merge_steps(s: *mut BmSession, first: usize) -> BmChange;
    pub fn bm_session_set_step_pause(s: *mut BmSession, at: usize, seconds: f64) -> BmChange;
    pub fn bm_session_set_step_pauses(
        s: *mut BmSession,
        at: *const usize,
        seconds: *const f64,
        n: usize,
    ) -> BmChange;
    pub fn bm_session_set_step_fields(
        s: *mut BmSession,
        at: usize,
        title: *const c_char,
        notes: *const c_char,
        pause_after: f64,
        pin_order: bool,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_move_to_step(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        step: usize,
    ) -> BmChange;
    pub fn bm_session_reorder_in_step(
        s: *mut BmSession,
        step: usize,
        from: usize,
        to: usize,
    ) -> BmChange;

    pub fn bm_viewport_play(v: *mut BmViewport, on: bool);
    pub fn bm_viewport_play_range(v: *mut BmViewport, start: f64, end: f64);
    pub fn bm_viewport_seek(v: *mut BmViewport, seconds: f64);
    pub fn bm_viewport_set_playback_rate(v: *mut BmViewport, rate: f64);
    pub fn bm_viewport_set_playback_loop(v: *mut BmViewport, loop_: bool);
    pub fn bm_viewport_request_plan(v: *mut BmViewport);
    pub fn bm_viewport_regenerate_plan(v: *mut BmViewport, standard_preview: bool);
    pub fn bm_viewport_playback_state(v: *const BmViewport) -> BmPlaybackState;
    pub fn bm_viewport_plan_error(v: *const BmViewport) -> BmString;
    pub fn bm_viewport_planned_version(v: *const BmViewport) -> u64;
    pub fn bm_viewport_set_preferences(v: *mut BmViewport, p: BmViewportPreferences);
    pub fn bm_viewport_arrange(v: *mut BmViewport, step: i32, mode: BmAssemblyPreview);
    pub fn bm_viewport_build_order(v: *mut BmViewport, out: *mut u32, cap: usize) -> usize;

    pub fn bm_viewport_build_timeline(v: *const BmViewport) -> *mut BmTimeline;
    pub fn bm_timeline_info(t: *const BmTimeline) -> BmTimelineInfo;
    pub fn bm_timeline_flights_len(t: *const BmTimeline) -> usize;
    pub fn bm_timeline_flight_at(t: *const BmTimeline, i: usize) -> BmFlightRow;
    pub fn bm_timeline_notes_len(t: *const BmTimeline) -> usize;
    pub fn bm_timeline_note_at(t: *const BmTimeline, i: usize) -> *const c_char;
    pub fn bm_timeline_free(t: *mut BmTimeline);

    pub fn bm_lanes_new(t: *const BmTimeline, s: *const BmSession) -> *mut BmLanes;
    pub fn bm_lanes_runs_len(l: *const BmLanes) -> usize;
    pub fn bm_lanes_run_at(l: *const BmLanes, i: usize) -> BmLaneRun;
    pub fn bm_lanes_steps_len(l: *const BmLanes) -> usize;
    pub fn bm_lanes_step_at(l: *const BmLanes, i: usize) -> BmLaneStep;
    pub fn bm_lanes_step_flights(l: *const BmLanes, i: usize, out: *mut usize, cap: usize)
    -> usize;
    pub fn bm_lanes_submodels_len(l: *const BmLanes) -> usize;
    pub fn bm_lanes_submodel_at(l: *const BmLanes, i: usize) -> BmLaneSubmodel;
    pub fn bm_lanes_submodel_pieces(
        l: *const BmLanes,
        i: usize,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_lanes_diagnostics(l: *const BmLanes, out: *mut usize, cap: usize) -> usize;
    pub fn bm_lanes_run_index_at(l: *const BmLanes, seconds: f64) -> i64;
    pub fn bm_lanes_travel(l: *const BmLanes, time: f64, duration: f64, forward: bool) -> f64;
    pub fn bm_lanes_arrival_target(
        l: *const BmLanes,
        t: *const BmTimeline,
        s: *const BmSession,
        time: f64,
        excluding: *const u32,
        n: usize,
        step: *mut i32,
        before: *mut usize,
        at: *mut f64,
    ) -> bool;
    pub fn bm_lanes_free(l: *mut BmLanes);

    pub fn bm_pack_lane(x: *const f64, width: *const f64, n: usize, rows_out: *mut u32) -> usize;

    pub fn bm_timeline_view_magnify(view: *mut BmTimelineView, factor: f64, screen_x: f64) -> bool;
    pub fn bm_timeline_view_zoom_by(
        view: *mut BmTimelineView,
        factor: f64,
        playhead: f64,
        duration: f64,
    ) -> bool;
    pub fn bm_timeline_view_fit(view: *mut BmTimelineView) -> bool;
    pub fn bm_timeline_view_reveal(
        view: *mut BmTimelineView,
        time: f64,
        duration: f64,
        centred: bool,
    ) -> bool;
    pub fn bm_timeline_view_pan_at_edge(view: *mut BmTimelineView, screen_x: f64) -> bool;
    pub fn bm_timeline_view_time_at(view: BmTimelineView, screen_x: f64, duration: f64) -> f64;
    pub fn bm_tick_interval(duration: f64, width: f64) -> f64;

    pub fn bm_session_move_arrival(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        step: usize,
        before: usize,
        force: bool,
    ) -> BmChange;
    pub fn bm_session_move_arrival_in_order(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        step: usize,
        before: usize,
        force: bool,
        order: *const u32,
        order_n: usize,
    ) -> BmChange;
    pub fn bm_session_reorder_arrival(
        s: *mut BmSession,
        step: usize,
        from: usize,
        to: usize,
    ) -> BmChange;
    pub fn bm_session_reorder_arrival_in_order(
        s: *mut BmSession,
        step: usize,
        from: usize,
        to: usize,
        order: *const u32,
        order_n: usize,
    ) -> BmChange;
    pub fn bm_session_set_arrival_pinned(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        pinned: bool,
    ) -> BmChange;
    pub fn bm_session_set_arrival_pinned_in_order(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        pinned: bool,
        order: *const u32,
        order_n: usize,
    ) -> BmChange;
    pub fn bm_session_arrival_pins(s: *const BmSession, out: *mut u32, cap: usize) -> usize;
    pub fn bm_session_hero_settings(s: *const BmSession) -> BmHeroSettings;
    pub fn bm_session_set_hero_settings(s: *mut BmSession, hero: BmHeroSettings) -> BmChange;
    pub fn bm_session_sequence_move(s: *const BmSession, segment: BmSegment) -> bool;
    pub fn bm_session_set_sequence_move(
        s: *mut BmSession,
        segment: BmSegment,
        on: bool,
    ) -> BmChange;
    pub fn bm_session_set_sequence_duration(
        s: *mut BmSession,
        segment: BmSegment,
        seconds: f64,
    ) -> BmChange;
    pub fn bm_session_regenerate_steps(s: *mut BmSession, order: *const u32, n: usize) -> BmChange;
    pub fn bm_session_move_to_new_step(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        index: usize,
    ) -> BmChange;
    pub fn bm_session_undo_depth(s: *const BmSession) -> usize;

    pub fn bm_session_build_settings(s: *const BmSession) -> BmBuildSettings;
    pub fn bm_session_set_join(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        from_file: bool,
        mode: u8,
    ) -> BmChange;
    pub fn bm_session_create_side_build(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        mode: u8,
    ) -> BmChange;
    pub fn bm_session_remove_side_build(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        from_file: bool,
    ) -> BmChange;
    pub fn bm_session_set_build_settings(s: *mut BmSession, settings: BmBuildSettings) -> BmChange;
    pub fn bm_session_staging_settings(s: *const BmSession) -> BmStagingSettings;
    pub fn bm_session_set_staging_settings(
        s: *mut BmSession,
        settings: BmStagingSettings,
    ) -> BmChange;
    pub fn bm_session_staging_turn(s: *const BmSession) -> f64;
    pub fn bm_session_set_staging_turn(s: *mut BmSession, degrees: f64) -> BmChange;
    pub fn bm_session_moved_waiting_parts(s: *const BmSession) -> usize;
    pub fn bm_session_put_back_waiting_parts(s: *mut BmSession) -> BmChange;
    pub fn bm_session_apply_staging(
        s: *mut BmSession,
        settings: BmStagingSettings,
        turn: f64,
        straighten: bool,
    ) -> BmChange;
    pub fn bm_session_turn_waiting_part(s: *mut BmSession, piece: u32, degrees: f64) -> BmChange;
    pub fn bm_viewport_can_turn_waiting_part(v: *const BmViewport, piece: u32) -> bool;
    pub fn bm_viewport_waiting_turn_to_match(v: *const BmViewport, piece: u32) -> f64;
    pub fn bm_viewport_can_move_waiting_part(v: *const BmViewport, piece: u32) -> bool;
    pub fn bm_viewport_is_piece_unseated(v: *const BmViewport, piece: u32) -> bool;
    pub fn bm_viewport_waiting_block(v: *const BmViewport, piece: u32) -> std::ffi::c_int;
    pub fn bm_viewport_begin_waiting_drag(v: *mut BmViewport, piece: u32, x: f64, y: f64) -> bool;
    pub fn bm_viewport_drag_waiting_part(v: *mut BmViewport, x: f64, y: f64) -> BmVec3;
    pub fn bm_viewport_end_waiting_drag(v: *mut BmViewport) -> BmVec3;
    pub fn bm_session_shift_waiting_part(s: *mut BmSession, piece: u32, delta: BmVec3) -> BmChange;
    pub fn bm_session_waiting_shift(s: *const BmSession, piece: u32) -> BmVec3;
    pub fn bm_session_assembly_planes(s: *const BmSession) -> *mut BmAssemblyPlanes;
    pub fn bm_viewport_assembly_planes(v: *const BmViewport) -> *mut BmAssemblyPlanes;
    pub fn bm_assembly_planes_loose_pieces_follow(p: *const BmAssemblyPlanes) -> bool;
    pub fn bm_assembly_planes_show_model_at_spot(p: *const BmAssemblyPlanes) -> bool;
    pub fn bm_assembly_planes_focused_is_root(p: *const BmAssemblyPlanes) -> bool;
    pub fn bm_assembly_planes_len(p: *const BmAssemblyPlanes) -> usize;
    pub fn bm_assembly_planes_at(p: *const BmAssemblyPlanes, i: usize) -> BmAssemblyPlaneRow;
    pub fn bm_assembly_planes_free(p: *mut BmAssemblyPlanes);
    pub fn bm_session_set_assembly_spot(
        s: *mut BmSession,
        item: u64,
        spot: *const BmAssemblySpot,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_set_assembly_spot_options(
        s: *mut BmSession,
        loose_pieces_follow: bool,
        show_model_at_spot: bool,
    ) -> BmChange;
    pub fn bm_viewport_floor_point(
        v: *const BmViewport,
        x: f64,
        y: f64,
        level_y: f64,
        out: *mut BmVec3,
    ) -> bool;
    pub fn bm_session_snap_mix(s: *const BmSession) -> BmSnapMix;
    pub fn bm_session_set_snap_mix(s: *mut BmSession, mix: BmSnapMix) -> BmChange;
    pub fn bm_snap_mix_preset(name: *const c_char) -> BmSnapMix;
    pub fn bm_write_snap_preview(
        mix: BmSnapMix,
        example: BmSnapExample,
        recordings: *const c_char,
        file: *const c_char,
    ) -> bool;
    pub fn bm_viewport_write_snap_track(
        v: *mut BmViewport,
        file: *const c_char,
        recordings: *const c_char,
    ) -> BmString;
    // Keyframes
    pub fn bm_session_key_scene(s: *const BmSession) -> BmKeyScene;
    pub fn bm_session_set_key_scene(s: *mut BmSession, scene: BmKeyScene) -> BmChange;
    pub fn bm_session_key_objects(s: *const BmSession) -> *mut BmKeyObjects;
    pub fn bm_key_objects_len(o: *const BmKeyObjects) -> usize;
    pub fn bm_key_objects_at(o: *const BmKeyObjects, i: usize) -> BmKeyObjectRow;
    pub fn bm_key_objects_keys(
        o: *const BmKeyObjects,
        i: usize,
        out: *mut BmKeyframe,
        cap: usize,
    ) -> usize;
    pub fn bm_key_objects_members(
        o: *const BmKeyObjects,
        i: usize,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_key_objects_markers(
        o: *const BmKeyObjects,
        i: usize,
        frames: *mut i32,
        channels: *mut usize,
        cap: usize,
    ) -> usize;
    pub fn bm_key_objects_free(o: *mut BmKeyObjects);
    pub fn bm_key_adjacent_frame(
        frames: *const i32,
        n: usize,
        frame: i32,
        after: bool,
        out: *mut i32,
    ) -> bool;
    pub fn bm_session_key_value(
        s: *const BmSession,
        piece: u32,
        channel: i32,
        frame: f64,
        submodel: bool,
    ) -> f64;
    pub fn bm_session_set_keys(
        s: *mut BmSession,
        piece: u32,
        keys: *const BmKeyframe,
        n: usize,
        continuing: bool,
        submodel: bool,
    ) -> BmChange;
    pub fn bm_session_remove_keys(
        s: *mut BmSession,
        piece: u32,
        keys: *const BmKeyframe,
        n: usize,
        submodel: bool,
    ) -> BmChange;
    pub fn bm_session_move_keys(
        s: *mut BmSession,
        piece: u32,
        keys: *const BmKeyframe,
        n: usize,
        offset: i32,
        submodel: bool,
    ) -> BmChange;
    pub fn bm_session_move_key_rows(
        s: *mut BmSession,
        picks: *const BmKeyRowPick,
        n: usize,
        offset: i32,
    ) -> BmChange;
    pub fn bm_session_remove_key_rows(
        s: *mut BmSession,
        picks: *const BmKeyRowPick,
        n: usize,
    ) -> BmChange;
    pub fn bm_session_set_baked_keys(
        s: *mut BmSession,
        piece: u32,
        keys: *const BmKeyframe,
        n: usize,
    ) -> BmChange;
    pub fn bm_session_has_editable_flight_keys(s: *const BmSession, piece: u32) -> bool;
    pub fn bm_session_add_flight_path_point(s: *mut BmSession, piece: u32, frame: i32) -> BmChange;
    pub fn bm_session_set_flight_path_point(
        s: *mut BmSession,
        piece: u32,
        frame: i32,
        at: BmVec3,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_delete_flight_path_point(
        s: *mut BmSession,
        piece: u32,
        frame: i32,
    ) -> BmChange;
    pub fn bm_session_return_flight_to_planner(s: *mut BmSession, piece: u32) -> BmChange;
    pub fn bm_session_use_flight_in_build(
        s: *mut BmSession,
        piece: u32,
        route: *const BmFlightPose,
        n: usize,
    ) -> BmChange;
    pub fn bm_session_use_flight_in_build_with_points(
        s: *mut BmSession,
        piece: u32,
        route: *const BmFlightPose,
        n: usize,
        points: *const f64,
        points_n: usize,
    ) -> BmChange;
    pub fn bm_session_flight_points(
        s: *const BmSession,
        piece: u32,
        out: *mut f64,
        cap: usize,
    ) -> usize;
    pub fn bm_viewport_use_keyframes(v: *mut BmViewport, enabled: bool);
    pub fn bm_viewport_flight_path(v: *mut BmViewport, piece: u32) -> *mut BmFlightPath;
    pub fn bm_flight_path_line(
        p: *const BmFlightPath,
        out: *mut BmFlightPathPoint,
        cap: usize,
    ) -> usize;
    pub fn bm_flight_path_keys(
        p: *const BmFlightPath,
        out: *mut BmFlightPathPoint,
        cap: usize,
    ) -> usize;
    pub fn bm_flight_path_free(p: *mut BmFlightPath);
    pub fn bm_viewport_drag_facing_view(
        v: *const BmViewport,
        through: BmVec3,
        x0: f64,
        y0: f64,
        x1: f64,
        y1: f64,
    ) -> BmVec3;
    pub fn bm_viewport_edited_flight_route(
        v: *mut BmViewport,
        piece: u32,
        out: *mut BmFlightPose,
        cap: usize,
    ) -> usize;
    pub fn bm_viewport_edited_flight_span(
        v: *mut BmViewport,
        piece: u32,
        first_frame: *mut i32,
        last_frame: *mut i32,
    ) -> bool;
    pub fn bm_key_offset_limits(
        scene: BmKeyScene,
        earliest: i32,
        latest: i32,
        lower: *mut i32,
        upper: *mut i32,
    );
    pub fn bm_linked_key_scene(scene: BmKeyScene, enabled: bool, build_duration: f64)
    -> BmKeyScene;
    pub fn bm_flight_keys_start(scene: BmKeyScene, flight_start: f64) -> f64;
    pub fn bm_auto_key_values(
        tool: i32,
        origin: BmVec3,
        change: BmVec3,
        frame: i32,
        out: *mut BmKeyframe,
        cap: usize,
    ) -> usize;
    pub fn bm_auto_key_target(
        s: *const BmSession,
        selection: *const u32,
        n: usize,
        auto_key: bool,
        key_submodel: i64,
        piece: *mut u32,
        submodel: *mut bool,
    ) -> bool;
    // Camera
    pub fn bm_session_camera_keys(s: *const BmSession, clock: i32) -> *mut BmCameraKeys;
    pub fn bm_camera_keys_len(k: *const BmCameraKeys) -> usize;
    pub fn bm_camera_keys_at(k: *const BmCameraKeys, i: usize) -> BmCameraKey;
    pub fn bm_camera_key_at(k: *const BmCameraKeys, now: f64, fps: f64) -> i64;
    pub fn bm_camera_keys_free(k: *mut BmCameraKeys);
    pub fn bm_session_camera_moves(s: *const BmSession, clock: i32) -> *mut BmCameraMoves;
    pub fn bm_camera_moves_len(m: *const BmCameraMoves) -> usize;
    pub fn bm_camera_moves_at(m: *const BmCameraMoves, i: usize) -> BmCameraMove;
    pub fn bm_camera_moves_free(m: *mut BmCameraMoves);
    pub fn bm_camera_presets() -> *mut BmCameraPresets;
    pub fn bm_camera_presets_len(p: *const BmCameraPresets) -> usize;
    pub fn bm_camera_presets_at(p: *const BmCameraPresets, i: usize) -> BmCameraPreset;
    pub fn bm_camera_presets_free(p: *mut BmCameraPresets);
    pub fn bm_session_camera_director_style(s: *const BmSession, clock: i32) -> BmString;
    pub fn bm_session_add_camera_key(
        s: *mut BmSession,
        clock: i32,
        seconds: f64,
        view: BmSceneCamera,
        fps: f64,
        duration: f64,
    ) -> BmChange;
    pub fn bm_session_set_camera_key_view(
        s: *mut BmSession,
        clock: i32,
        id: *const c_char,
        view: BmSceneCamera,
    ) -> BmChange;
    pub fn bm_session_move_camera_key(
        s: *mut BmSession,
        clock: i32,
        id: *const c_char,
        seconds: f64,
        fps: f64,
        duration: f64,
    ) -> BmChange;
    pub fn bm_session_remove_camera_key(
        s: *mut BmSession,
        clock: i32,
        id: *const c_char,
    ) -> BmChange;
    pub fn bm_session_set_camera_key_target(
        s: *mut BmSession,
        clock: i32,
        id: *const c_char,
        target: *const c_char,
    ) -> BmChange;
    pub fn bm_session_set_camera_key(
        s: *mut BmSession,
        clock: i32,
        key: BmCameraKey,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_set_camera_move(
        s: *mut BmSession,
        clock: i32,
        m: BmCameraMove,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_session_choose_camera_preset(
        s: *mut BmSession,
        clock: i32,
        from: *const c_char,
        preset: *const c_char,
        distance: f64,
    ) -> BmChange;
    pub fn bm_session_stop_auto_direct(s: *mut BmSession, clock: i32) -> BmChange;
    pub fn bm_session_clear_camera_track(s: *mut BmSession, clock: i32) -> BmChange;
    pub fn bm_session_export_camera(s: *const BmSession) -> BmString;
    pub fn bm_session_set_export_camera(s: *mut BmSession, camera: *const c_char) -> BmChange;
    pub fn bm_session_scene_cameras(s: *const BmSession) -> *mut BmSceneCameras;
    pub fn bm_scene_cameras_len(c: *const BmSceneCameras) -> usize;
    pub fn bm_scene_cameras_at(c: *const BmSceneCameras, i: usize) -> BmSceneCamera;
    pub fn bm_scene_cameras_active_id(c: *const BmSceneCameras) -> *const c_char;
    pub fn bm_scene_cameras_use_for_video(c: *const BmSceneCameras) -> bool;
    pub fn bm_scene_cameras_free(c: *mut BmSceneCameras);
    pub fn bm_session_save_scene_camera(s: *mut BmSession, camera: BmSceneCamera) -> BmChange;
    pub fn bm_session_remove_scene_camera(s: *mut BmSession, id: *const c_char) -> BmChange;
    pub fn bm_session_activate_scene_camera(s: *mut BmSession, id: *const c_char) -> BmChange;
    pub fn bm_viewport_capture_scene_camera(v: *const BmViewport) -> BmSceneCamera;
    pub fn bm_viewport_camera_track_view(v: *mut BmViewport, seconds: f64) -> BmSceneCamera;
    pub fn bm_scene_camera_free(camera: BmSceneCamera);
    pub fn bm_viewport_recall_scene_camera(v: *mut BmViewport, id: *const c_char) -> bool;
    pub fn bm_viewport_follows_camera_track(v: *mut BmViewport) -> bool;
    pub fn bm_viewport_set_director_preview(v: *mut BmViewport, directed: bool);
    pub fn bm_viewport_film(
        v: *mut BmViewport,
        camera: i32,
        aspect: f64,
        share: f64,
        angles: BmViewAngles,
        scene_camera_id: *const c_char,
    );
    pub fn bm_viewport_end_film(v: *mut BmViewport);
    pub fn bm_camera_clock_info(
        clock: i32,
        s: *const BmSession,
        build_fps: f64,
        build_duration: f64,
        build_ready: bool,
    ) -> BmCameraClockInfo;
    pub fn bm_can_auto_direct(clock: i32, s: *const BmSession, build_ready: bool) -> bool;
    pub fn bm_add_camera_key_from_view(
        s: *mut BmSession,
        v: *mut BmViewport,
        clock: i32,
        now: f64,
        info: BmCameraClockInfo,
        id: *mut BmString,
        added: *mut bool,
    ) -> BmChange;
    pub fn bm_aim_camera_key(
        s: *mut BmSession,
        v: *mut BmViewport,
        clock: i32,
        key: BmCameraKey,
        target: *const c_char,
    ) -> BmChange;
    pub fn bm_auto_direct(
        s: *mut BmSession,
        v: *mut BmViewport,
        clock: i32,
        style: *const c_char,
    ) -> BmChange;
    // Motion, bake, audit and joints
    pub fn bm_session_motion_fields(
        s: *const BmSession,
        scope: i32,
        step: usize,
        pieces: *const u32,
        n: usize,
    ) -> BmMotionFields;
    pub fn bm_session_set_motion_fields(
        s: *mut BmSession,
        scope: i32,
        step: usize,
        pieces: *const u32,
        n: usize,
        fields: BmMotionFields,
    ) -> BmChange;
    pub fn bm_session_side_build_path(
        s: *const BmSession,
        pieces: *const u32,
        n: usize,
        from_file: bool,
        out: *mut BmVec3,
        cap: usize,
    ) -> usize;
    pub fn bm_session_set_side_build_path(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        from_file: bool,
        path: *const BmVec3,
        count: usize,
    ) -> BmChange;
    pub fn bm_viewport_side_build_route(
        v: *const BmViewport,
        pieces: *const u32,
        n: usize,
        out: *mut BmVec3,
        cap: usize,
    ) -> usize;
    pub fn bm_viewport_side_build_spot(
        v: *const BmViewport,
        pieces: *const u32,
        n: usize,
        x: *mut f64,
        z: *mut f64,
    ) -> bool;
    pub fn bm_session_side_build(
        s: *const BmSession,
        pieces: *const u32,
        n: usize,
        from_file: bool,
    ) -> BmSideBuild;
    pub fn bm_session_set_side_build(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        from_file: bool,
        settings: BmSideBuild,
    ) -> BmChange;
    pub fn bm_effective_motion(
        s: *const BmSession,
        scope: i32,
        step: usize,
        fields: BmMotionFields,
    ) -> BmMotionFields;
    pub fn bm_flight_phases(
        effective: BmMotionFields,
        travel: *mut f64,
        hover: *mut f64,
        landing: *mut f64,
    );
    pub fn bm_viewport_capture_flight_bake(
        v: *mut BmViewport,
        pieces: *const u32,
        n: usize,
        detach: bool,
    ) -> *mut BmFlightBake;
    pub fn bm_flight_bake_replaces_keys(b: *const BmFlightBake) -> bool;
    pub fn bm_flight_bake_prepare(b: *mut BmFlightBake) -> BmFlightBakeResult;
    pub fn bm_session_apply_flight_bake(s: *mut BmSession, b: *mut BmFlightBake) -> BmChange;
    pub fn bm_flight_bake_free(b: *mut BmFlightBake);
    pub fn bm_viewport_audit_motion(v: *mut BmViewport, piece: u32) -> *mut BmMotionAudit;
    pub fn bm_motion_audit_check(a: *mut BmMotionAudit) -> *mut BmMotionReport;
    pub fn bm_motion_audit_free(a: *mut BmMotionAudit);
    pub fn bm_motion_report_counts(
        r: *const BmMotionReport,
        tested_frames: *mut i32,
        stride: *mut i32,
        intervals: *mut i32,
    );
    pub fn bm_motion_report_error(r: *const BmMotionReport) -> *const c_char;
    pub fn bm_motion_report_contacts_len(r: *const BmMotionReport) -> usize;
    pub fn bm_motion_report_contact_at(r: *const BmMotionReport, i: usize) -> BmMotionContact;
    pub fn bm_motion_report_free(r: *mut BmMotionReport);
    pub fn bm_inspection_capture(s: *const BmSession) -> *mut BmInspection;
    pub fn bm_inspection_joints(
        i: *mut BmInspection,
        selection: *const u32,
        n: usize,
        show_all: bool,
        check_geometry: bool,
    ) -> *mut BmJoints;
    pub fn bm_joints_len(j: *const BmJoints) -> usize;
    pub fn bm_joints_at(j: *const BmJoints, i: usize) -> BmJointRow;
    pub fn bm_joints_error(j: *const BmJoints) -> *const c_char;
    pub fn bm_joints_free(j: *mut BmJoints);
    pub fn bm_inspection_body(i: *mut BmInspection, piece: u32, out: *mut u32, cap: usize)
    -> usize;
    pub fn bm_inspection_change_joint(
        i: *mut BmInspection,
        fixed: u32,
        moving: u32,
        degrees: f64,
        collision: bool,
    ) -> *mut BmJointEdit;
    pub fn bm_joint_edit_pieces(e: *const BmJointEdit, out: *mut u32, cap: usize) -> usize;
    pub fn bm_joint_edit_pivot(e: *const BmJointEdit) -> u32;
    pub fn bm_joint_edit_pose(e: *const BmJointEdit, rotation: *mut BmMat3, position: *mut BmVec3);
    pub fn bm_joint_edit_error(e: *const BmJointEdit) -> *const c_char;
    pub fn bm_joint_edit_free(e: *mut BmJointEdit);
    pub fn bm_inspection_free(i: *mut BmInspection);
    pub fn bm_session_place_moved(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        anchor: u32,
        rotation: BmMat3,
        position: BmVec3,
        generation: u64,
        version: u64,
    ) -> BmChange;
    pub fn bm_session_insertion_direction(s: *const BmSession, piece: u32) -> BmVec3;
    pub fn bm_session_set_insertion_direction(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        direction: BmVec3,
    ) -> BmChange;
    // Look, file exports, export options, recorder
    pub fn bm_session_render_look(s: *const BmSession) -> BmRenderLook;
    pub fn bm_session_set_render_look(s: *mut BmSession, look: BmRenderLook) -> BmChange;
    pub fn bm_scenes() -> *mut BmScenes;
    pub fn bm_scenes_len(s: *const BmScenes) -> usize;
    pub fn bm_scenes_at(s: *const BmScenes, i: usize) -> BmScenePreset;
    pub fn bm_scenes_free(s: *mut BmScenes);
    pub fn bm_session_plan_bytes(s: *const BmSession) -> BmString;
    pub fn bm_session_mpd_bytes(s: *const BmSession) -> BmString;
    pub fn bm_session_submodel_mpd_bytes(s: *const BmSession, model: *const c_char) -> BmString;
    pub fn bm_session_submodel_project_bytes(s: *const BmSession, model: *const c_char)
    -> BmString;
    pub fn bm_session_ldr_bytes(s: *const BmSession) -> BmString;
    pub fn bm_session_studio_io_bytes(s: *const BmSession) -> BmString;
    pub fn bm_movie_size(shape: i32, resolution: i32) -> BmFrameSize;
    pub fn bm_still_size(shape: i32, large: bool) -> BmFrameSize;
    pub fn bm_movie_bit_rate(width: i32, height: i32, fps: i32, quality: i32) -> i32;
    pub fn bm_view_angles(camera: BmCamera) -> BmViewAngles;
    pub fn bm_movie_arguments(choice: BmMovieChoice) -> *mut BmStrings;
    pub fn bm_movie_summary(choice: BmMovieChoice) -> BmString;
    pub fn bm_still_arguments(choice: BmStillChoice, look: BmRenderLook) -> *mut BmStrings;
    pub fn bm_still_summary(choice: BmStillChoice, logo: bool) -> BmString;
    pub fn bm_default_movie_camera(s: *const BmSession, batch: bool, has_angle: bool) -> i32;
    pub fn bm_movie_allows_track(
        s: *const BmSession,
        choice: BmMovieChoice,
        batch: bool,
        focused_model_chosen: bool,
    ) -> bool;
    pub fn bm_submodel_video_targets(
        s: *const BmSession,
        ids: *const *const c_char,
        n: usize,
        filter: bool,
    ) -> *mut BmVideoTargets;
    pub fn bm_video_targets_len(t: *const BmVideoTargets) -> usize;
    pub fn bm_video_targets_title(t: *const BmVideoTargets, i: usize) -> *const c_char;
    pub fn bm_video_targets_path_len(t: *const BmVideoTargets, i: usize) -> usize;
    pub fn bm_video_targets_path_at(t: *const BmVideoTargets, i: usize, j: usize) -> *const c_char;
    pub fn bm_video_targets_free(t: *mut BmVideoTargets);
    pub fn bm_safe_file_stem(name: *const c_char) -> BmString;
    pub fn bm_display_name(raw: *const c_char) -> BmString;
    pub fn bm_stamp_logo(png: *const c_char, logo: *const c_char, corner: i32) -> BmString;
    pub fn bm_run_editor_movie(args: *const *const c_char, n: usize) -> i32;
    pub fn bm_recorder_start(
        path: *const c_char,
        width: i32,
        height: i32,
        error: *mut BmString,
    ) -> *mut BmRecorder;
    pub fn bm_recorder_append(
        r: *mut BmRecorder,
        rgba: *const u8,
        len: usize,
        width: i32,
        height: i32,
        seconds: f64,
    ) -> bool;
    pub fn bm_recorder_size(r: *const BmRecorder) -> BmFrameSize;
    pub fn bm_recorder_finish(r: *mut BmRecorder) -> BmString;
    pub fn bm_recorder_free(r: *mut BmRecorder);
    pub fn bm_movie_frame_count(path: *const c_char) -> i64;
    pub fn bm_movie_audio_seconds(path: *const c_char) -> f64;
    // Model checks, loose pieces, habit fits, fitting parts and inventory
    pub fn bm_session_show(s: *mut BmSession, pieces: *const u32, n: usize);
    pub fn bm_session_part_at(
        s: *const BmSession,
        piece: u32,
        name: *mut BmString,
        description: *mut BmString,
        category: *mut BmString,
    );
    pub fn bm_session_part_color(s: *const BmSession, piece: u32) -> i32;
    pub fn bm_inspection_check_model(i: *mut BmInspection) -> *mut BmModelChecks;
    pub fn bm_model_checks_len(c: *const BmModelChecks) -> usize;
    pub fn bm_model_checks_kind(c: *const BmModelChecks, i: usize) -> i32;
    pub fn bm_model_checks_title(c: *const BmModelChecks, i: usize) -> *const c_char;
    pub fn bm_model_checks_detail(c: *const BmModelChecks, i: usize) -> *const c_char;
    pub fn bm_model_checks_pieces(
        c: *const BmModelChecks,
        i: usize,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_model_checks_error(c: *const BmModelChecks) -> *const c_char;
    pub fn bm_model_checks_free(c: *mut BmModelChecks);
    pub fn bm_inspection_loose_pieces(i: *mut BmInspection) -> *mut BmLoosePieces;
    pub fn bm_loose_pieces_len(l: *const BmLoosePieces) -> usize;
    pub fn bm_loose_pieces_at(l: *const BmLoosePieces, i: usize) -> BmLoosePiece;
    pub fn bm_loose_pieces_note(l: *const BmLoosePieces, i: usize) -> *const c_char;
    pub fn bm_loose_pieces_error(l: *const BmLoosePieces) -> *const c_char;
    pub fn bm_loose_pieces_free(l: *mut BmLoosePieces);
    pub fn bm_loose_initial_choice(l: *const BmLoosePieces, out: *mut u32, cap: usize) -> usize;
    pub fn bm_loose_waiting_on(
        l: *const BmLoosePieces,
        piece: u32,
        chosen: *const u32,
        n: usize,
    ) -> u32;
    pub fn bm_loose_uncheck(
        l: *const BmLoosePieces,
        piece: u32,
        chosen: *const u32,
        n: usize,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_loose_detail(l: *const BmLoosePieces, i: usize, onto_name: *const c_char)
    -> BmString;
    pub fn bm_inspection_habit_fits(
        i: *mut BmInspection,
        piece: u32,
        limit: usize,
    ) -> *mut BmHabitFits;
    pub fn bm_habit_fits_len(h: *const BmHabitFits) -> usize;
    pub fn bm_habit_fits_at(h: *const BmHabitFits, i: usize) -> BmHabitFit;
    pub fn bm_habit_fits_name(h: *const BmHabitFits, i: usize) -> *const c_char;
    pub fn bm_habit_fits_description(h: *const BmHabitFits, i: usize) -> *const c_char;
    pub fn bm_habit_fits_joint(h: *const BmHabitFits, i: usize) -> *const c_char;
    pub fn bm_habit_fits_why(h: *const BmHabitFits, i: usize) -> *const c_char;
    pub fn bm_habit_fits_free(h: *mut BmHabitFits);
    pub fn bm_inspection_fitting_parts(
        i: *mut BmInspection,
        piece: u32,
        candidates: *const *const c_char,
        n: usize,
        limit: usize,
    ) -> *mut BmFittingParts;
    pub fn bm_fitting_parts_len(f: *const BmFittingParts) -> usize;
    pub fn bm_fitting_parts_name(f: *const BmFittingParts, i: usize) -> *const c_char;
    pub fn bm_fitting_parts_contact(f: *const BmFittingParts, i: usize) -> BmVec3;
    pub fn bm_fitting_parts_free(f: *mut BmFittingParts);
    pub fn bm_session_pose_of(s: *const BmSession, piece: u32) -> BmPieceMove;
    pub fn bm_inspection_fits(
        i: *mut BmInspection,
        moving: u32,
        target: u32,
        out: *mut BmPieceMove,
        cap: usize,
    ) -> usize;
    pub fn bm_session_seat_pieces(
        s: *mut BmSession,
        moves: *const BmPieceMove,
        n: usize,
        generation: u64,
        version: u64,
    ) -> BmChange;
    pub fn bm_session_reset_poses(
        s: *mut BmSession,
        moves: *const BmPieceMove,
        n: usize,
        generation: u64,
        version: u64,
    ) -> BmChange;
    pub fn bm_inventory_capture(s: *const BmSession, step: i32) -> *mut BmInventory;
    pub fn bm_inventory_prepare(
        inv: *mut BmInventory,
        path: *const c_char,
    ) -> *mut BmInventoryReport;
    pub fn bm_inventory_report_error(r: *const BmInventoryReport) -> *const c_char;
    pub fn bm_inventory_report_pieces(r: *const BmInventoryReport) -> usize;
    pub fn bm_inventory_report_spares(r: *const BmInventoryReport) -> usize;
    pub fn bm_inventory_report_invalid_rows(r: *const BmInventoryReport) -> usize;
    pub fn bm_inventory_report_missing_len(r: *const BmInventoryReport) -> usize;
    pub fn bm_inventory_report_missing_at(r: *const BmInventoryReport, i: usize) -> *const c_char;
    pub fn bm_inventory_report_free(r: *mut BmInventoryReport);
    pub fn bm_session_import_inventory(s: *mut BmSession, inv: *const BmInventory) -> BmChange;
    pub fn bm_inventory_free(inv: *mut BmInventory);
    // Submodel focus and extended joint kinematics
    pub fn bm_session_focus(s: *mut BmSession, path: *const *const c_char, n: usize) -> BmChange;
    pub fn bm_session_focused(s: *const BmSession) -> BmString;
    pub fn bm_session_focus_path(s: *const BmSession) -> BmString;
    pub fn bm_session_use_pieces(
        s: *const BmSession,
        piece: u32,
        out: *mut u32,
        cap: usize,
    ) -> usize;
    pub fn bm_lanes_submodel_path(l: *const BmLanes, i: usize) -> BmString;
    pub fn bm_inspection_joint_info(
        i: *mut BmInspection,
        fixed: u32,
        moving: u32,
        collision: bool,
    ) -> *mut BmJointInfoHandle;
    pub fn bm_joint_info_data(h: *const BmJointInfoHandle) -> BmJointInfo;
    pub fn bm_joint_info_pieces(h: *const BmJointInfoHandle, out: *mut u32, cap: usize) -> usize;
    pub fn bm_joint_info_min_blocker(h: *const BmJointInfoHandle) -> *const c_char;
    pub fn bm_joint_info_max_blocker(h: *const BmJointInfoHandle) -> *const c_char;
    pub fn bm_joint_info_error(h: *const BmJointInfoHandle) -> *const c_char;
    pub fn bm_joint_info_free(h: *mut BmJointInfoHandle);
    pub fn bm_inspection_change_joint_ex(
        i: *mut BmInspection,
        fixed: u32,
        moving: u32,
        degrees: f64,
        slide_ldu: f64,
        axis_override: BmVec3,
        collision: bool,
    ) -> *mut BmJointEdit;

    // ---- Submodels, groups, scale and import into ----
    pub fn bm_session_free_submodel_name(s: *const BmSession, preferred: *const c_char)
    -> BmString;
    pub fn bm_session_new_submodel(s: *mut BmSession, name: *const c_char) -> BmChange;
    pub fn bm_session_make_submodel(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        name: *const c_char,
    ) -> BmChange;
    pub fn bm_session_extract(s: *mut BmSession, piece: u32) -> BmChange;
    pub fn bm_session_move_to_model(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        submodel: *const c_char,
    ) -> BmChange;
    pub fn bm_session_rename_submodel(
        s: *mut BmSession,
        from: *const c_char,
        to: *const c_char,
    ) -> BmChange;
    pub fn bm_session_delete_submodel(s: *mut BmSession, submodel: *const c_char) -> BmChange;
    pub fn bm_session_make_unique(s: *mut BmSession, piece: u32) -> BmChange;
    pub fn bm_session_set_group(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        group: *const c_char,
    ) -> BmChange;
    pub fn bm_session_group_names(s: *const BmSession) -> BmString;
    pub fn bm_session_groups_of(s: *const BmSession, pieces: *const u32, n: usize) -> BmString;
    pub fn bm_session_select_group(s: *mut BmSession, group: *const c_char);
    pub fn bm_session_scale(
        s: *mut BmSession,
        pieces: *const u32,
        n: usize,
        factor: BmVec3,
        axes: BmMat3,
        pivot: BmVec3,
        continuing: bool,
    ) -> BmChange;
    pub fn bm_model_import_read(path: *const c_char) -> *mut BmModelImport;
    pub fn bm_model_import_error(m: *const BmModelImport) -> *const c_char;
    pub fn bm_session_import_model(
        s: *mut BmSession,
        m: *const BmModelImport,
        into: *const c_char,
        generation: u64,
    ) -> BmChange;
    pub fn bm_model_import_free(m: *mut BmModelImport);
}

/// Every function declared above, for the header agreement test.
pub const DECLARED: &[&str] = &[
    "bm_string_free",
    "bm_ldraw_directory",
    "bm_engine_version",
    "bm_session_new",
    "bm_session_free",
    "bm_session_open",
    "bm_open_result_free",
    "bm_session_title",
    "bm_session_piece_count",
    "bm_session_generation",
    "bm_session_select",
    "bm_session_selection",
    "bm_viewport_new",
    "bm_metal_available",
    "bm_viewport_free",
    "bm_viewport_ok",
    "bm_viewport_resize",
    "bm_viewport_draw",
    "bm_viewport_needs_draw",
    "bm_viewport_readback",
    "bm_viewport_orbit",
    "bm_viewport_pan",
    "bm_viewport_zoom_toward",
    "bm_viewport_fit_all",
    "bm_viewport_view",
    "bm_viewport_set_background",
    "bm_viewport_set_orthographic",
    "bm_viewport_pick",
    "bm_viewport_marquee",
    "bm_viewport_frame_selection",
    "bm_change_free",
    "bm_session_new_blank",
    "bm_session_project_bytes",
    "bm_session_imported",
    "bm_session_dirty",
    "bm_session_mark_saved",
    "bm_session_version",
    "bm_session_structure_version",
    "bm_session_can_undo",
    "bm_session_can_redo",
    "bm_session_undo_name",
    "bm_session_redo_name",
    "bm_session_undo",
    "bm_session_redo",
    "bm_session_remove",
    "bm_session_select_all",
    "bm_session_select_none",
    "bm_session_hide",
    "bm_session_show_all",
    "bm_session_pieces_of_row",
    "bm_session_outline",
    "bm_outline_len",
    "bm_outline_row",
    "bm_outline_free",
    "bm_session_snapshot",
    "bm_snapshot_info",
    "bm_snapshot_piece_len",
    "bm_snapshot_piece",
    "bm_snapshot_free",
    "bm_colors",
    "bm_colors_len",
    "bm_colors_at",
    "bm_colors_free",
    "bm_struct_size",
    "bm_session_move",
    "bm_session_rotate",
    "bm_session_recolor",
    "bm_session_duplicate",
    "bm_session_replace_part",
    "bm_session_end_gesture",
    "bm_session_axes_of",
    "bm_session_copy",
    "bm_session_paste",
    "bm_session_paste_posed",
    "bm_viewport_camera",
    "bm_viewport_selection_center",
    "bm_arrow_axis",
    "bm_gizmo_shape",
    "bm_gizmo_free",
    "bm_gizmo_line_len",
    "bm_gizmo_line",
    "bm_gizmo_ring_len",
    "bm_gizmo_ring_handle",
    "bm_gizmo_ring",
    "bm_gizmo_hit",
    "bm_handle_axis",
    "bm_drag_move",
    "bm_drag_rotate",
    "bm_project_point",
    "bm_library_parts",
    "bm_common_parts",
    "bm_parts_len",
    "bm_parts_at",
    "bm_parts_free",
    "bm_part_categories",
    "bm_strings_len",
    "bm_strings_at",
    "bm_strings_free",
    "bm_part_preview_new",
    "bm_part_preview_free",
    "bm_part_preview_render",
    "bm_picture_info",
    "bm_picture_rgba",
    "bm_picture_free",
    "bm_placement_preview_free",
    "bm_viewport_preview_part",
    "bm_viewport_placement_preview",
    "bm_viewport_clear_placement_preview",
    "bm_viewport_show_rest",
    "bm_session_place_part",
    "bm_session_steps",
    "bm_steps_len",
    "bm_steps_at",
    "bm_steps_free",
    "bm_session_step_items",
    "bm_items_len",
    "bm_items_at",
    "bm_item_pieces",
    "bm_items_free",
    "bm_session_pieces_of_step",
    "bm_session_insert_step",
    "bm_session_delete_step",
    "bm_session_move_step",
    "bm_session_split_step",
    "bm_session_merge_steps",
    "bm_session_set_step_pause",
    "bm_session_set_step_pauses",
    "bm_session_stop_auto_direct",
    "bm_session_set_step_fields",
    "bm_session_move_to_step",
    "bm_session_reorder_in_step",
    "bm_viewport_play",
    "bm_viewport_play_range",
    "bm_viewport_seek",
    "bm_viewport_set_playback_rate",
    "bm_viewport_set_playback_loop",
    "bm_viewport_request_plan",
    "bm_viewport_regenerate_plan",
    "bm_viewport_playback_state",
    "bm_viewport_plan_error",
    "bm_viewport_planned_version",
    "bm_viewport_set_preferences",
    "bm_viewport_arrange",
    "bm_viewport_build_order",
    "bm_viewport_build_timeline",
    "bm_timeline_info",
    "bm_timeline_flights_len",
    "bm_timeline_flight_at",
    "bm_timeline_notes_len",
    "bm_timeline_note_at",
    "bm_timeline_free",
    "bm_lanes_new",
    "bm_lanes_runs_len",
    "bm_lanes_run_at",
    "bm_lanes_steps_len",
    "bm_lanes_step_at",
    "bm_lanes_step_flights",
    "bm_lanes_submodels_len",
    "bm_lanes_submodel_at",
    "bm_lanes_submodel_pieces",
    "bm_lanes_diagnostics",
    "bm_lanes_run_index_at",
    "bm_lanes_travel",
    "bm_lanes_arrival_target",
    "bm_lanes_free",
    "bm_pack_lane",
    "bm_timeline_view_magnify",
    "bm_timeline_view_zoom_by",
    "bm_timeline_view_fit",
    "bm_timeline_view_reveal",
    "bm_timeline_view_pan_at_edge",
    "bm_timeline_view_time_at",
    "bm_tick_interval",
    "bm_session_move_arrival",
    "bm_session_move_arrival_in_order",
    "bm_session_reorder_arrival",
    "bm_session_reorder_arrival_in_order",
    "bm_session_set_arrival_pinned",
    "bm_session_set_arrival_pinned_in_order",
    "bm_session_hero_settings",
    "bm_session_set_hero_settings",
    "bm_session_sequence_move",
    "bm_session_set_sequence_move",
    "bm_viewport_shot_camera",
    "bm_session_arrival_pins",
    "bm_session_set_sequence_duration",
    "bm_session_regenerate_steps",
    "bm_session_move_to_new_step",
    "bm_session_undo_depth",
    "bm_session_build_settings",
    "bm_session_set_build_settings",
    "bm_session_staging_settings",
    "bm_session_set_staging_settings",
    "bm_session_staging_turn",
    "bm_session_set_staging_turn",
    "bm_session_moved_waiting_parts",
    "bm_session_put_back_waiting_parts",
    "bm_session_apply_staging",
    "bm_session_turn_waiting_part",
    "bm_session_set_join",
    "bm_session_create_side_build",
    "bm_session_remove_side_build",
    "bm_viewport_can_turn_waiting_part",
    "bm_viewport_waiting_turn_to_match",
    "bm_viewport_can_move_waiting_part",
    "bm_viewport_is_piece_unseated",
    "bm_viewport_waiting_block",
    "bm_viewport_begin_waiting_drag",
    "bm_viewport_drag_waiting_part",
    "bm_viewport_end_waiting_drag",
    "bm_session_shift_waiting_part",
    "bm_session_waiting_shift",
    "bm_session_assembly_planes",
    "bm_viewport_assembly_planes",
    "bm_assembly_planes_loose_pieces_follow",
    "bm_assembly_planes_show_model_at_spot",
    "bm_assembly_planes_focused_is_root",
    "bm_assembly_planes_len",
    "bm_assembly_planes_at",
    "bm_assembly_planes_free",
    "bm_session_set_assembly_spot",
    "bm_session_set_assembly_spot_options",
    "bm_viewport_floor_point",
    "bm_session_snap_mix",
    "bm_session_set_snap_mix",
    "bm_snap_mix_preset",
    "bm_write_snap_preview",
    "bm_viewport_write_snap_track",
    "bm_session_key_scene",
    "bm_session_set_key_scene",
    "bm_session_key_objects",
    "bm_key_objects_len",
    "bm_key_objects_at",
    "bm_key_objects_keys",
    "bm_key_objects_members",
    "bm_key_objects_markers",
    "bm_key_objects_free",
    "bm_key_adjacent_frame",
    "bm_session_key_value",
    "bm_session_set_keys",
    "bm_session_remove_keys",
    "bm_session_move_keys",
    "bm_session_move_key_rows",
    "bm_session_remove_key_rows",
    "bm_session_set_baked_keys",
    "bm_session_has_editable_flight_keys",
    "bm_session_add_flight_path_point",
    "bm_session_set_flight_path_point",
    "bm_session_delete_flight_path_point",
    "bm_session_return_flight_to_planner",
    "bm_session_use_flight_in_build",
    "bm_session_use_flight_in_build_with_points",
    "bm_session_flight_points",
    "bm_viewport_use_keyframes",
    "bm_viewport_flight_path",
    "bm_flight_path_line",
    "bm_flight_path_keys",
    "bm_flight_path_free",
    "bm_viewport_drag_facing_view",
    "bm_viewport_edited_flight_route",
    "bm_viewport_edited_flight_span",
    "bm_key_offset_limits",
    "bm_linked_key_scene",
    "bm_flight_keys_start",
    "bm_auto_key_values",
    "bm_auto_key_target",
    "bm_session_camera_keys",
    "bm_camera_keys_len",
    "bm_camera_keys_at",
    "bm_camera_key_at",
    "bm_camera_keys_free",
    "bm_session_camera_moves",
    "bm_camera_moves_len",
    "bm_camera_moves_at",
    "bm_camera_moves_free",
    "bm_camera_presets",
    "bm_camera_presets_len",
    "bm_camera_presets_at",
    "bm_camera_presets_free",
    "bm_session_camera_director_style",
    "bm_session_add_camera_key",
    "bm_session_set_camera_key_view",
    "bm_session_move_camera_key",
    "bm_session_remove_camera_key",
    "bm_session_set_camera_key_target",
    "bm_session_set_camera_key",
    "bm_session_set_camera_move",
    "bm_session_choose_camera_preset",
    "bm_session_clear_camera_track",
    "bm_session_export_camera",
    "bm_session_set_export_camera",
    "bm_session_scene_cameras",
    "bm_scene_cameras_len",
    "bm_scene_cameras_at",
    "bm_scene_cameras_active_id",
    "bm_scene_cameras_use_for_video",
    "bm_scene_cameras_free",
    "bm_session_save_scene_camera",
    "bm_session_remove_scene_camera",
    "bm_session_activate_scene_camera",
    "bm_viewport_capture_scene_camera",
    "bm_viewport_camera_track_view",
    "bm_scene_camera_free",
    "bm_viewport_recall_scene_camera",
    "bm_viewport_follows_camera_track",
    "bm_viewport_set_director_preview",
    "bm_camera_clock_info",
    "bm_can_auto_direct",
    "bm_add_camera_key_from_view",
    "bm_aim_camera_key",
    "bm_auto_direct",
    "bm_session_motion_fields",
    "bm_session_side_build",
    "bm_viewport_side_build_spot",
    "bm_session_side_build_path",
    "bm_session_set_side_build_path",
    "bm_viewport_side_build_route",
    "bm_session_set_side_build",
    "bm_session_set_motion_fields",
    "bm_effective_motion",
    "bm_flight_phases",
    "bm_viewport_capture_flight_bake",
    "bm_flight_bake_replaces_keys",
    "bm_flight_bake_prepare",
    "bm_session_apply_flight_bake",
    "bm_flight_bake_free",
    "bm_viewport_audit_motion",
    "bm_motion_audit_check",
    "bm_motion_audit_free",
    "bm_motion_report_counts",
    "bm_motion_report_error",
    "bm_motion_report_contacts_len",
    "bm_motion_report_contact_at",
    "bm_motion_report_free",
    "bm_inspection_capture",
    "bm_inspection_joints",
    "bm_joints_len",
    "bm_joints_at",
    "bm_joints_error",
    "bm_joints_free",
    "bm_inspection_body",
    "bm_inspection_change_joint",
    "bm_joint_edit_pieces",
    "bm_joint_edit_pivot",
    "bm_joint_edit_pose",
    "bm_joint_edit_error",
    "bm_joint_edit_free",
    "bm_inspection_free",
    "bm_session_place_moved",
    "bm_session_insertion_direction",
    "bm_session_set_insertion_direction",
    "bm_session_render_look",
    "bm_session_set_render_look",
    "bm_scenes",
    "bm_scenes_len",
    "bm_scenes_at",
    "bm_scenes_free",
    "bm_session_plan_bytes",
    "bm_session_mpd_bytes",
    "bm_session_submodel_mpd_bytes",
    "bm_session_submodel_project_bytes",
    "bm_session_ldr_bytes",
    "bm_session_studio_io_bytes",
    "bm_movie_size",
    "bm_still_size",
    "bm_movie_bit_rate",
    "bm_view_angles",
    "bm_movie_arguments",
    "bm_movie_summary",
    "bm_still_arguments",
    "bm_still_summary",
    "bm_default_movie_camera",
    "bm_movie_allows_track",
    "bm_submodel_video_targets",
    "bm_video_targets_len",
    "bm_video_targets_title",
    "bm_video_targets_path_len",
    "bm_video_targets_path_at",
    "bm_video_targets_free",
    "bm_safe_file_stem",
    "bm_display_name",
    "bm_stamp_logo",
    "bm_run_editor_movie",
    "bm_recorder_start",
    "bm_recorder_append",
    "bm_recorder_size",
    "bm_recorder_finish",
    "bm_recorder_free",
    "bm_movie_frame_count",
    "bm_movie_audio_seconds",
    "bm_session_show",
    "bm_session_part_at",
    "bm_session_part_color",
    "bm_inspection_check_model",
    "bm_model_checks_len",
    "bm_model_checks_kind",
    "bm_model_checks_title",
    "bm_model_checks_detail",
    "bm_model_checks_pieces",
    "bm_model_checks_error",
    "bm_model_checks_free",
    "bm_inspection_loose_pieces",
    "bm_loose_pieces_len",
    "bm_loose_pieces_at",
    "bm_loose_pieces_note",
    "bm_loose_pieces_error",
    "bm_loose_pieces_free",
    "bm_loose_initial_choice",
    "bm_loose_waiting_on",
    "bm_loose_uncheck",
    "bm_loose_detail",
    "bm_inspection_habit_fits",
    "bm_habit_fits_len",
    "bm_habit_fits_at",
    "bm_habit_fits_name",
    "bm_habit_fits_description",
    "bm_habit_fits_joint",
    "bm_habit_fits_why",
    "bm_habit_fits_free",
    "bm_inspection_fitting_parts",
    "bm_fitting_parts_len",
    "bm_fitting_parts_name",
    "bm_fitting_parts_contact",
    "bm_fitting_parts_free",
    "bm_session_seat_pieces",
    "bm_session_reset_poses",
    "bm_inventory_capture",
    "bm_inventory_prepare",
    "bm_inventory_report_error",
    "bm_inventory_report_pieces",
    "bm_inventory_report_spares",
    "bm_inventory_report_invalid_rows",
    "bm_inventory_report_missing_len",
    "bm_inventory_report_missing_at",
    "bm_inventory_report_free",
    "bm_session_import_inventory",
    "bm_inventory_free",
    "bm_session_focus",
    "bm_session_focused",
    "bm_session_focus_path",
    "bm_session_use_pieces",
    "bm_lanes_submodel_path",
    "bm_inspection_joint_info",
    "bm_joint_info_data",
    "bm_joint_info_pieces",
    "bm_joint_info_min_blocker",
    "bm_joint_info_max_blocker",
    "bm_joint_info_error",
    "bm_joint_info_free",
    "bm_inspection_change_joint_ex",
    "bm_session_free_submodel_name",
    "bm_session_new_submodel",
    "bm_session_make_submodel",
    "bm_session_extract",
    "bm_session_move_to_model",
    "bm_session_rename_submodel",
    "bm_session_delete_submodel",
    "bm_session_make_unique",
    "bm_session_set_group",
    "bm_session_group_names",
    "bm_session_groups_of",
    "bm_session_select_group",
    "bm_session_scale",
    "bm_model_import_read",
    "bm_model_import_error",
    "bm_session_import_model",
    "bm_model_import_free",
    "bm_session_pose_of",
    "bm_inspection_fits",
    "bm_viewport_film",
    "bm_viewport_end_film",
];
