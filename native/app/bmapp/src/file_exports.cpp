// File › Export's model formats beyond MPD and the plan: flattened LDR and Studio .io.
#include <optional>
#include "bm/doc/source.h"
#include "bm/io.h"
#include "bmapp/session.h"
#include "session_impl.h"

namespace bmapp {
namespace {

/// The whole document flattened from its root, whatever submodel is focused.
std::optional<bm::Model> wholeModel(const Session::Impl& s) {
  if (!s.library || !s.full) return std::nullopt;
  return bm::doc::flatten(s.source, *s.library, *s.full).model;
}

}  // namespace

std::string Session::ldrBytes() const {
  const auto model = wholeModel(*impl_);
  return model ? bm::io::toLDraw(*model) : "";
}

std::string Session::studioIoBytes() const {
  const auto model = wholeModel(*impl_);
  if (!model) return "";
  return bm::io::writeStudioIo(mpdBytes(), model->pieces().size());
}

}  // namespace bmapp
