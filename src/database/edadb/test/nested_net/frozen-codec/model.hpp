#pragma once
#include <cstdint>
#include <optional>
#include <string>
#include <tuple>
#include <vector>
using I = int64_t;
struct Point {
  I vec_idx{};
  int32_t x{}, y{};
  bool operator==(const Point &) const = default;
};
struct Rect {
  I vec_idx{};
  int32_t xl{}, yl{}, xh{}, yh{};
  bool operator==(const Rect &) const = default;
};
struct ViaRef {
  I ord{};
  std::string via_name;
  I point_index{};
  bool operator==(const ViaRef &) const = default;
};
struct PinRef {
  I ord{};
  std::string instance_name, pin_name;
  bool operator==(const PinRef &) const = default;
};
struct Segment {
  I id{}, vec_idx{};
  std::string layer_name;
  bool is_via{}, is_rect{};
  std::optional<Rect> delta_rect;
  std::vector<ViaRef> via_refs;
  std::vector<I> virtual_point_indices;
  std::vector<Point> points;
  bool operator==(const Segment &) const = default;
};
struct Wire {
  I id{}, vec_idx{};
  int32_t wire_state{};
  std::string shield_name;
  std::vector<Segment> segments;
  bool operator==(const Wire &) const = default;
};
struct Net {
  I id{}, ord{};
  std::string name, original_name;
  int32_t connect_type{}, source_type{}, weight{}, xtalk{};
  bool fix_bump{};
  double frequency{};
  std::vector<std::string> io_pin_names;
  std::vector<PinRef> instance_pin_refs;
  std::vector<Wire> wires;
  bool operator==(const Net &) const = default;
};
template <class T> struct RecordFields;
template <class C, class M> struct Field {
  const char *name;
  M C::*ptr;
};
#define F(T, M)                                                                \
  Field { #M, &T::M }
#define SCHEMA(T, ...)                                                         \
  template <> struct RecordFields<T> {                                         \
    static constexpr auto members = std::make_tuple(__VA_ARGS__);              \
  };
SCHEMA(Point, F(Point, vec_idx), F(Point, x), F(Point, y))
SCHEMA(Rect, F(Rect, vec_idx), F(Rect, xl), F(Rect, yl), F(Rect, xh),
       F(Rect, yh))
SCHEMA(ViaRef, F(ViaRef, ord), F(ViaRef, via_name), F(ViaRef, point_index))
SCHEMA(PinRef, F(PinRef, ord), F(PinRef, instance_name), F(PinRef, pin_name))
SCHEMA(Segment, F(Segment, id), F(Segment, vec_idx), F(Segment, layer_name),
       F(Segment, is_via), F(Segment, is_rect), F(Segment, delta_rect),
       F(Segment, via_refs), F(Segment, virtual_point_indices),
       F(Segment, points))
SCHEMA(Wire, F(Wire, id), F(Wire, vec_idx), F(Wire, wire_state),
       F(Wire, shield_name), F(Wire, segments))
SCHEMA(Net, F(Net, id), F(Net, ord), F(Net, name), F(Net, original_name),
       F(Net, connect_type), F(Net, source_type), F(Net, weight), F(Net, xtalk),
       F(Net, fix_bump), F(Net, frequency), F(Net, io_pin_names),
       F(Net, instance_pin_refs), F(Net, wires))
#undef F
#undef SCHEMA
template <class T> struct Vec {
  static constexpr bool yes = false;
};
template <class T> struct Vec<std::vector<T>> {
  static constexpr bool yes = true;
  using Item = T;
};
template <class T> struct Opt {
  static constexpr bool yes = false;
};
template <class T> struct Opt<std::optional<T>> {
  static constexpr bool yes = true;
  using Item = T;
};
template <class T>
constexpr bool scalar =
    std::is_arithmetic_v<T> || std::is_same_v<T, std::string>;
template <class T, class Fn> void fields(T &v, Fn fn) {
  std::apply([&](auto... f) { (fn(f.name, v.*f.ptr), ...); },
             RecordFields<std::remove_cv_t<T>>::members);
}
