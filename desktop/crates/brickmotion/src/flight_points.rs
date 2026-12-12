//! The control points of a flight path. A baked flight is keyed on every frame, far too dense to
//! shape by hand, so the path is edited through the few points that give it its shape: its ends,
//! its bends, its holds and any key set apart from the rest. The keys between two control points
//! follow them smoothly and keep their frames, so a reshaped flight has no kinks at the edges of
//! the edit and keeps its timing. Pure geometry, in LDU.
use std::collections::BTreeSet;

use bm::Vec3;
use bm::keys::FlightPathPoint;

/// Keys closer than this are one place (a hold).
const STILL: f64 = 0.05;

/// One control point: the keys `first..=last` of the path, all in one place.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Point {
    pub first: usize,
    pub last: usize,
    /// The frame that names it: where the part leaves its first hold, or arrives at any other.
    pub frame: i32,
}

impl Point {
    pub fn hold(&self) -> bool {
        self.last > self.first
    }
}

fn mul(v: Vec3, k: f64) -> Vec3 {
    Vec3::new(v.x * k, v.y * k, v.z * k)
}

pub fn lerp(a: Vec3, b: Vec3, t: f64) -> Vec3 {
    a + mul(b - a, t)
}

pub fn length(v: Vec3) -> f64 {
    (v.x * v.x + v.y * v.y + v.z * v.z).sqrt()
}

fn smooth(t: f64) -> f64 {
    let t = t.clamp(0.0, 1.0);
    t * t * (3.0 - 2.0 * t)
}

fn segment_distance(p: Vec3, a: Vec3, b: Vec3) -> f64 {
    let (d, r) = (b - a, p - a);
    let len = d.x * d.x + d.y * d.y + d.z * d.z;
    let t = if len > 0.0 {
        ((r.x * d.x + r.y * d.y + r.z * d.z) / len).clamp(0.0, 1.0)
    } else {
        0.0
    };
    length(p - lerp(a, b, t))
}

/// The keys in one place around `i`.
fn hold(keys: &[FlightPathPoint], i: usize) -> (usize, usize) {
    let still = |j: usize| length(keys[j].at - keys[i].at) <= STILL;
    let (mut first, mut last) = (i, i);
    while first > 0 && still(first - 1) {
        first -= 1;
    }
    while last + 1 < keys.len() && still(last + 1) {
        last += 1;
    }
    (first, last)
}

fn simplify(
    keys: &[FlightPathPoint],
    a: usize,
    b: usize,
    tolerance: f64,
    out: &mut BTreeSet<usize>,
) {
    let mut open = vec![(a, b)];
    while let Some((a, b)) = open.pop() {
        let far = (a + 1..b)
            .map(|i| (i, segment_distance(keys[i].at, keys[a].at, keys[b].at)))
            .max_by(|x, y| x.1.total_cmp(&y.1));
        if let Some((i, d)) = far
            && d > tolerance
        {
            out.insert(i);
            open.push((a, i));
            open.push((i, b));
        }
    }
}

/// The frames of the control points that give `keys` its shape.
pub fn shape(keys: &[FlightPathPoint]) -> BTreeSet<i32> {
    let Some(end) = keys.len().checked_sub(1) else {
        return BTreeSet::new();
    };
    let mut at = BTreeSet::from([0, end]);
    // A stop in mid-air, two frames or more.
    let mut i = 0;
    while i <= end {
        let last = hold(keys, i).1;
        if last > i + 1 {
            at.insert(i);
        }
        i = last + 1;
    }
    // A key set by hand stands apart from its neighbours.
    for i in 1..end {
        if keys[i].frame - keys[i - 1].frame > 1 && keys[i + 1].frame - keys[i].frame > 1 {
            at.insert(i);
        }
    }
    let reach = keys
        .iter()
        .map(|k| length(k.at - keys[0].at))
        .fold(0.0, f64::max);
    let anchors: Vec<usize> = at.iter().copied().collect();
    for w in anchors.windows(2) {
        simplify(keys, w[0], w[1], (reach * 0.015).max(2.0), &mut at);
    }
    at.into_iter().map(|i| keys[i].frame).collect()
}

/// The control points at `frames`, with the path's ends always among them.
pub fn points(keys: &[FlightPathPoint], frames: &BTreeSet<i32>) -> Vec<Point> {
    let mut out: Vec<Point> = Vec::new();
    for (i, k) in keys.iter().enumerate() {
        if (i != 0 && i + 1 != keys.len() && !frames.contains(&k.frame))
            || out.last().is_some_and(|p| i <= p.last)
        {
            continue;
        }
        let (first, last) = hold(keys, i);
        // An ease into the last point can creep within its hold: never reach back over it.
        let first = out.last().map_or(first, |p| first.max(p.last + 1));
        let name = if first == 0 { last } else { first };
        out.push(Point {
            first,
            last,
            frame: keys[name].frame,
        });
    }
    out
}

/// How far along the path each key is.
pub fn arc(keys: &[FlightPathPoint]) -> Vec<f64> {
    let mut sum = 0.0;
    (0..keys.len())
        .map(|i| {
            if i > 0 {
                sum += length(keys[i].at - keys[i - 1].at);
            }
            sum
        })
        .collect()
}

fn fraction(s: &[f64], a: usize, b: usize, i: usize) -> f64 {
    let span = s[b] - s[a];
    if span > 1e-9 {
        (s[i] - s[a]) / span
    } else {
        (i - a) as f64 / (b - a).max(1) as f64
    }
}

/// How much of a drag each point takes: 1 for a picked one, falling over `reach` points to either
/// side. A locked point takes none.
pub fn weights(
    points: &[Point],
    picked: &BTreeSet<i32>,
    reach: usize,
    locked: &[usize],
) -> Vec<f64> {
    (0..points.len())
        .map(|i| {
            if locked.contains(&i) {
                return 0.0;
            }
            let near = (0..points.len())
                .filter(|j| picked.contains(&points[*j].frame))
                .map(|j| i.abs_diff(j))
                .min();
            match near {
                Some(0) => 1.0,
                Some(d) if d <= reach => smooth(1.0 - d as f64 / (reach + 1) as f64),
                _ => 0.0,
            }
        })
        .collect()
}

/// Moves each control point by its own amount; the keys between follow. Returns the moved keys
/// (index, how far). A point with no amount stays, and so does every key beyond it.
pub fn deform(
    keys: &[FlightPathPoint],
    points: &[Point],
    by: &[Option<Vec3>],
) -> Vec<(usize, Vec3)> {
    let s = arc(keys);
    let mut out = Vec::new();
    for (i, p) in points.iter().enumerate() {
        if let Some(d) = by[i] {
            out.extend((p.first..=p.last).map(|k| (k, d)));
        }
        if let Some(n) = points.get(i + 1)
            && (by[i].is_some() || by[i + 1].is_some())
        {
            let (a, b) = (by[i].unwrap_or(Vec3::ZERO), by[i + 1].unwrap_or(Vec3::ZERO));
            out.extend(
                (p.last + 1..n.first)
                    .map(|k| (k, lerp(a, b, smooth(fraction(&s, p.last, n.first, k))))),
            );
        }
    }
    out
}

/// The picked points laid in a line from the first to the last; each key keeps its share of the way.
pub fn straighten(keys: &[FlightPathPoint], a: &Point, b: &Point) -> Vec<(usize, Vec3)> {
    let s = arc(keys);
    (a.last + 1..b.first)
        .map(|k| {
            (
                k,
                lerp(
                    keys[a.last].at,
                    keys[b.first].at,
                    fraction(&s, a.last, b.first, k),
                ) - keys[k].at,
            )
        })
        .collect()
}

/// Rounds the path through the picked points: each key moves toward its neighbours, a few times
/// over, between the points either side of each picked run. Holds stay put, and with `seated` so
/// does the last half of the way into the last point: the part still comes straight onto its studs.
pub fn soften(
    keys: &[FlightPathPoint],
    points: &[Point],
    picked: &BTreeSet<i32>,
    seated: bool,
) -> Vec<(usize, Vec3)> {
    let free = |i: usize| {
        i > 0 && i + 1 < points.len() && picked.contains(&points[i].frame) && !points[i].hold()
    };
    let s = arc(keys);
    let mut out = Vec::new();
    let mut i = 0;
    while i < points.len() {
        if !free(i) {
            i += 1;
            continue;
        }
        let start = i;
        while free(i) {
            i += 1;
        }
        let (a, mut b) = (points[start - 1].last, points[i].first);
        if seated && i + 1 == points.len() {
            let from = points[i - 1].last;
            b = (from..=b)
                .find(|&k| fraction(&s, from, b, k) >= 0.5)
                .unwrap_or(b)
                .min(b.saturating_sub(1))
                .max(from);
        }
        if b < a + 2 {
            continue;
        }
        let mut at: Vec<Vec3> = keys[a..=b].iter().map(|k| k.at).collect();
        // Enough passes to carry across the span, few enough to leave its overall shape.
        for _ in 0..((b - a) * 2).clamp(1, 200) {
            let old = at.clone();
            for k in 1..at.len() - 1 {
                // A long gap weighs less: the key sits between its neighbours by time.
                let (p, q, r) = (
                    keys[a + k - 1].frame,
                    keys[a + k].frame,
                    keys[a + k + 1].frame,
                );
                let mid = lerp(
                    old[k - 1],
                    old[k + 1],
                    f64::from(q - p) / f64::from((r - p).max(1)),
                );
                at[k] = lerp(old[k], mid, 0.5);
            }
        }
        out.extend((a + 1..b).map(|k| (k, at[k - a] - keys[k].at)));
    }
    out
}

/// Takes the bends out at `gone`: each goes onto the straight line between the points that stay.
pub fn dissolve(
    keys: &[FlightPathPoint],
    points: &[Point],
    gone: &BTreeSet<i32>,
) -> Vec<(usize, Vec3)> {
    let s = arc(keys);
    let kept = |i: &usize| *i == 0 || *i + 1 == points.len() || !gone.contains(&points[*i].frame);
    let by: Vec<Option<Vec3>> = (0..points.len())
        .map(|i| {
            if kept(&i) {
                return None;
            }
            let a = points[(0..i).rev().find(kept)?].last;
            let b = points[(i + 1..points.len()).find(kept)?].first;
            let k = points[i].first;
            Some(lerp(keys[a].at, keys[b].at, fraction(&s, a, b, k)) - keys[k].at)
        })
        .collect();
    deform(keys, points, &by)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Speed {
    Even,
    Ease,
}

/// Re-times the keys between two points without changing the shape: (key, the time, in old frames,
/// whose pose it takes).
pub fn retime(keys: &[FlightPathPoint], a: &Point, b: &Point, speed: Speed) -> Vec<(usize, f64)> {
    let s = arc(keys);
    let (ka, kb) = (a.last, b.first);
    let total = s[kb] - s[ka];
    if total < 1e-6 {
        return Vec::new();
    }
    let (fa, fb) = (f64::from(keys[ka].frame), f64::from(keys[kb].frame));
    (ka + 1..kb)
        .map(|k| {
            let t = (f64::from(keys[k].frame) - fa) / (fb - fa);
            let want = s[ka] + total * if speed == Speed::Ease { smooth(t) } else { t };
            let j = (ka + 1..=kb).find(|&j| s[j] >= want).unwrap_or(kb);
            let seg = s[j] - s[j - 1];
            let u = if seg > 1e-12 {
                (want - s[j - 1]) / seg
            } else {
                0.0
            };
            let (f0, f1) = (f64::from(keys[j - 1].frame), f64::from(keys[j].frame));
            (k, f0 + (f1 - f0) * u)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn path(at: &[(i32, f64, f64)]) -> Vec<FlightPathPoint> {
        at.iter()
            .map(|&(frame, x, y)| FlightPathPoint {
                frame,
                at: Vec3::new(x, y, 0.0),
            })
            .collect()
    }

    /// Waits, climbs 200 over 20 frames, crosses 400 over 20, waits.
    fn corner() -> Vec<FlightPathPoint> {
        let mut v = vec![(0, 0.0, 0.0), (9, 0.0, 0.0)];
        v.extend((0..=20).map(|i| (10 + i, 0.0, f64::from(i) * 10.0)));
        v.extend((1..=20).map(|i| (30 + i, f64::from(i) * 20.0, 200.0)));
        v.push((500, 400.0, 200.0));
        path(&v)
    }

    fn applied(keys: &[FlightPathPoint], moved: &[(usize, Vec3)]) -> Vec<FlightPathPoint> {
        let mut out = keys.to_vec();
        for (i, d) in moved {
            out[*i].at = out[*i].at + *d;
        }
        out
    }

    #[test]
    fn a_dense_flight_has_its_ends_and_its_bend() {
        let k = corner();
        let p = points(&k, &shape(&k));
        assert_eq!(
            p.iter().map(|p| p.frame).collect::<Vec<_>>(),
            vec![10, 30, 50]
        );
        assert!(p[0].hold() && !p[1].hold() && p[2].hold());
    }

    #[test]
    fn keys_set_by_hand_are_all_points() {
        let k = path(&[
            (0, 0.0, 0.0),
            (20, 100.0, 0.0),
            (40, 200.0, 0.0),
            (60, 300.0, 0.0),
        ]);
        assert_eq!(shape(&k).len(), 4);
    }

    #[test]
    fn a_moved_hold_moves_whole() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let d = Vec3::new(0.0, 0.0, 30.0);
        let out = applied(&k, &deform(&k, &p, &[Some(d), None, None]));
        assert!(
            out[..=p[0].last]
                .iter()
                .all(|q| (q.at.z - 30.0).abs() < 1e-9),
            "no drift while it waits"
        );
        assert!(out[p[1].first..].iter().all(|q| q.at.z == 0.0));
    }

    #[test]
    fn keys_between_follow_without_a_kink() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let out = applied(
            &k,
            &deform(&k, &p, &[None, Some(Vec3::new(0.0, 0.0, 100.0)), None]),
        );
        assert_eq!(out[p[1].first].at.z, 100.0);
        let z: Vec<f64> = out[p[0].last..=p[1].first].iter().map(|q| q.at.z).collect();
        assert!(z.windows(2).all(|w| w[1] >= w[0]));
        assert!(
            z[1] < 1.0 && 100.0 - z[z.len() - 2] < 1.0,
            "leaves and arrives level"
        );
    }

    #[test]
    fn two_picked_points_carry_the_span_between_them() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let d = Some(Vec3::new(5.0, 0.0, 0.0));
        let moved = deform(&k, &p, &[d, d, None]);
        assert!(
            moved
                .iter()
                .filter(|(i, _)| *i <= p[1].last)
                .all(|(_, v)| (v.x - 5.0).abs() < 1e-9)
        );
    }

    #[test]
    fn reach_falls_off_and_spares_the_seat() {
        let p: Vec<Point> = (0..5)
            .map(|i| Point {
                first: i,
                last: i,
                frame: i as i32,
            })
            .collect();
        let w = weights(&p, &BTreeSet::from([2]), 2, &[4]);
        assert_eq!((w[2], w[4]), (1.0, 0.0));
        assert!(w[1] > w[0] && w[0] > 0.0 && (w[1] - w[3]).abs() < 1e-12);
    }

    #[test]
    fn dissolving_the_bend_makes_it_straight() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let out = applied(&k, &dissolve(&k, &p, &BTreeSet::from([30])));
        let c = out[p[1].first].at;
        assert!(segment_distance(c, k[0].at, k[k.len() - 1].at) < 1e-6);
    }

    #[test]
    fn softening_rounds_the_corner_and_keeps_the_ends() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let out = applied(&k, &soften(&k, &p, &BTreeSet::from([30]), false));
        let c = p[1].first;
        assert!(
            out[c].at.x > 10.0 && out[c].at.y < 195.0,
            "the corner is cut: {:?}",
            out[c].at
        );
        assert_eq!(out[p[0].last], k[p[0].last]);
        assert_eq!(out[p[2].first], k[p[2].first]);
    }

    #[test]
    fn straightening_keeps_frames_and_ends() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let out = applied(&k, &straighten(&k, &p[0], &p[2]));
        assert!(
            out.iter()
                .all(|q| segment_distance(q.at, k[0].at, k[k.len() - 1].at) < 1e-6)
        );
    }

    #[test]
    fn even_speed_takes_equal_steps() {
        let k = corner();
        let p = points(&k, &shape(&k));
        let at = |f: f64| {
            let j = k.iter().position(|q| f64::from(q.frame) >= f).unwrap();
            let (a, b) = (k[j - 1], k[j]);
            lerp(
                a.at,
                b.at,
                (f - f64::from(a.frame)) / f64::from(b.frame - a.frame),
            )
        };
        let r = retime(&k, &p[0], &p[2], Speed::Even);
        let pos: Vec<Vec3> = r.iter().map(|(_, f)| at(*f)).collect();
        // 600 LDU over 40 frames; a step across the corner is shorter as the crow flies.
        assert!(
            pos.windows(2)
                .filter(|w| (length(w[1] - w[0]) - 15.0).abs() < 1e-6)
                .count()
                >= pos.len() - 2
        );
        let e = retime(&k, &p[0], &p[2], Speed::Ease);
        assert!(length(at(e[0].1) - k[0].at) < 3.0, "starts gently");
    }

    #[test]
    fn empty_and_single_key_paths_are_safe() {
        assert!(points(&[], &shape(&[])).is_empty());
        let one = path(&[(3, 0.0, 0.0)]);
        assert_eq!(points(&one, &shape(&one)).len(), 1);
    }
}
