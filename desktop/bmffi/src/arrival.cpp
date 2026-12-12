// Arrivals, sequence timing, step regeneration and undo depth over bmapp::Session.
#include <algorithm>
#include <cstring>
#include <vector>

#include "bmffi.h"
#include "internal.h"

namespace {

bmapp::SequenceSegment toSegment(BmSegment s) {
  switch (s) {
    case BM_SEGMENT_INTRO: return bmapp::SequenceSegment::Intro;
    case BM_SEGMENT_BUILD: return bmapp::SequenceSegment::Build;
    case BM_SEGMENT_HERO: return bmapp::SequenceSegment::Hero;
  }
  return bmapp::SequenceSegment::Intro;
}

}  // namespace

extern "C" {

BmChange bm_session_move_arrival(BmSession* s, const uint32_t* pieces, size_t n, size_t step,
                                 size_t before, bool force) {
  return bmffi::change(s, [&] { return s->s->moveArrival(bmffi::list(pieces, n), step, before, force); });
}

BmChange bm_session_move_arrival_in_order(BmSession* s, const uint32_t* pieces, size_t n, size_t step,
                                          size_t before, bool force, const uint32_t* order, size_t order_n) {
  return bmffi::change(s, [&] {
    return s->s->moveArrivalInOrder(bmffi::list(pieces, n), step, before, force, bmffi::list(order, order_n));
  });
}

BmChange bm_session_reorder_arrival(BmSession* s, size_t step, size_t from, size_t to) {
  return bmffi::change(s, [&] { return s->s->reorderArrival(step, from, to); });
}

BmChange bm_session_reorder_arrival_in_order(BmSession* s, size_t step, size_t from, size_t to,
                                             const uint32_t* order, size_t order_n) {
  return bmffi::change(s, [&] {
    return s->s->reorderArrivalInOrder(step, from, to, bmffi::list(order, order_n));
  });
}

BmChange bm_session_set_arrival_pinned(BmSession* s, const uint32_t* pieces, size_t n, bool pinned) {
  return bmffi::change(s, [&] { return s->s->setArrivalPinned(bmffi::list(pieces, n), pinned); });
}

BmChange bm_session_set_arrival_pinned_in_order(BmSession* s, const uint32_t* pieces, size_t n, bool pinned,
                                                const uint32_t* order, size_t order_n) {
  return bmffi::change(s, [&] {
    return s->s->setArrivalPinnedInOrder(bmffi::list(pieces, n), pinned, bmffi::list(order, order_n));
  });
}

size_t bm_session_arrival_pins(const BmSession* s, uint32_t* out, size_t cap) {
  if (!s) return 0;
  return bmffi::guard<size_t>(0, [&] {
    const std::vector<uint32_t> pins = s->s->arrivalPins();
    if (out && cap > 0 && !pins.empty()) {
      const size_t n = std::min(pins.size(), cap);
      std::memcpy(out, pins.data(), n * sizeof(uint32_t));
    }
    return pins.size();
  });
}

BmChange bm_session_set_sequence_duration(BmSession* s, BmSegment segment, double seconds) {
  return bmffi::change(s, [&] { return s->s->setSequenceDuration(toSegment(segment), seconds); });
}

BmHeroSettings bm_session_hero_settings(const BmSession* s) {
  const auto out = [](const bmapp::HeroSettings& h) {
    return BmHeroSettings{h.move, h.turnModel, h.frame, h.degrees, h.elevation, h.margin, h.repeat};
  };
  if (!s) return out({});
  return bmffi::guard(out({}), [&] { return out(s->s->heroSettings()); });
}

BmChange bm_session_set_hero_settings(BmSession* s, BmHeroSettings h) {
  return bmffi::change(s, [&] {
    return s->s->setHeroSettings({h.move, h.turn_model, h.frame, h.degrees, h.elevation, h.margin, h.repeat});
  });
}

bool bm_session_sequence_move(const BmSession* s, BmSegment segment) {
  if (!s) return false;
  return bmffi::guard(false, [&] { return s->s->sequenceMove(toSegment(segment)); });
}

BmChange bm_session_set_sequence_move(BmSession* s, BmSegment segment, bool on) {
  return bmffi::change(s, [&] { return s->s->setSequenceMove(toSegment(segment), on); });
}

BmChange bm_session_regenerate_steps(BmSession* s, const uint32_t* order, size_t n) {
  return bmffi::change(s, [&] { return s->s->regenerateSteps(bmffi::list(order, n)); });
}

BmChange bm_session_move_to_new_step(BmSession* s, const uint32_t* pieces, size_t n, size_t index) {
  return bmffi::change(s, [&] { return s->s->moveToNewStep(bmffi::list(pieces, n), index); });
}

size_t bm_session_undo_depth(const BmSession* s) {
  if (!s) return 0;
  return bmffi::guard<size_t>(0, [&] { return s->s->undoDepth(); });
}

}  // extern "C"
