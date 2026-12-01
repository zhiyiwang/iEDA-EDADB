#pragma once
#include "duckdb.hpp"
#include "model.hpp"
#include <fstream>
#include <iomanip>
#include <stdexcept>
using namespace duckdb;
inline void require(bool ok, const std::string &msg) {
  if (!ok)
    throw std::runtime_error(msg);
}
template <class T> void text_out(std::ostream &s, const T &v) {
  if constexpr (std::is_same_v<T, std::string>)
    s << std::quoted(v) << ' ';
  else if constexpr (std::is_arithmetic_v<T>)
    s << v << ' ';
  else if constexpr (Vec<T>::yes) {
    s << v.size() << ' ';
    for (auto &x : v)
      text_out(s, x);
  } else if constexpr (Opt<T>::yes) {
    s << bool(v) << ' ';
    if (v)
      text_out(s, *v);
  } else
    fields(v, [&](auto, auto &x) { text_out(s, x); });
}
template <class T> void text_in(std::istream &s, T &v) {
  if constexpr (std::is_same_v<T, std::string>)
    s >> std::quoted(v);
  else if constexpr (std::is_arithmetic_v<T>)
    s >> v;
  else if constexpr (Vec<T>::yes) {
    size_t n;
    s >> n;
    require(bool(s) && n < 100000000, "list length");
    v.resize(n);
    for (auto &x : v)
      text_in(s, x);
  } else if constexpr (Opt<T>::yes) {
    bool present;
    s >> present;
    if (present) {
      v.emplace();
      text_in(s, *v);
    } else
      v.reset();
  } else
    fields(v, [&](auto, auto &x) { text_in(s, x); });
  require(bool(s), "input parse");
}
template <class T> LogicalType type() {
  if constexpr (std::is_same_v<T, I>)
    return LogicalType::BIGINT;
  else if constexpr (std::is_same_v<T, int32_t>)
    return LogicalType::INTEGER;
  else if constexpr (std::is_same_v<T, bool>)
    return LogicalType::BOOLEAN;
  else if constexpr (std::is_same_v<T, double>)
    return LogicalType::DOUBLE;
  else if constexpr (std::is_same_v<T, std::string>)
    return LogicalType::VARCHAR;
  else if constexpr (Vec<T>::yes)
    return LogicalType::LIST(type<typename Vec<T>::Item>());
  else if constexpr (Opt<T>::yes)
    return type<typename Opt<T>::Item>();
  else {
    T v{};
    child_list_t<LogicalType> cs;
    fields(v, [&](auto name, auto &x) {
      cs.emplace_back(name, type<std::remove_cvref_t<decltype(x)>>());
    });
    return LogicalType::STRUCT(cs);
  }
}
template <class T> void put(Vector &v, idx_t row, const T &x) {
  FlatVector::Validity(v).SetValid(row);
  if constexpr (Opt<T>::yes) {
    if (!x) {
      // SetValue propagates STRUCT NULL to its children as required by export.
      v.SetValue(row, Value(v.GetType()));
      return;
    }
    FlatVector::Validity(v).SetValid(row);
    put(v, row, *x);
  } else if constexpr (std::is_arithmetic_v<T>)
    FlatVector::GetData<T>(v)[row] = x;
  else if constexpr (std::is_same_v<T, std::string>)
    FlatVector::GetData<string_t>(v)[row] =
        StringVector::AddString(v, x.data(), x.size());
  else if constexpr (Vec<T>::yes) {
    auto off = ListVector::GetListSize(v);
    ListVector::Reserve(v, off + x.size());
    auto e = FlatVector::GetData<list_entry_t>(v);
    e[row] = {off, x.size()};
    ListVector::SetListSize(v, off + x.size());
    auto &ch = ListVector::GetEntry(v);
    for (size_t j = 0; j < x.size(); ++j)
      put(ch, off + j, x[j]);
  } else {
    auto &cs = StructVector::GetEntries(v);
    size_t k = 0;
    fields(x, [&](auto, auto &m) { put(*cs[k++], row, m); });
  }
}
template <class T> void get(Vector &v, idx_t row, T &x) {
  if constexpr (Opt<T>::yes) {
    if (!FlatVector::Validity(v).RowIsValid(row)) {
      x.reset();
      return;
    }
    x.emplace();
    get(v, row, *x);
  } else {
    require(FlatVector::Validity(v).RowIsValid(row), "unexpected null");
    if constexpr (std::is_arithmetic_v<T>)
      x = FlatVector::GetData<T>(v)[row];
    else if constexpr (std::is_same_v<T, std::string>) {
      auto s = FlatVector::GetData<string_t>(v)[row];
      x.assign(s.GetData(), s.GetSize());
    } else if constexpr (Vec<T>::yes) {
      auto e = FlatVector::GetData<list_entry_t>(v)[row];
      x.resize(e.length);
      auto &ch = ListVector::GetEntry(v);
      for (size_t j = 0; j < e.length; ++j)
        get(ch, e.offset + j, x[j]);
    } else {
      auto &cs = StructVector::GetEntries(v);
      size_t k = 0;
      fields(x, [&](auto, auto &m) { get(*cs[k++], row, m); });
    }
  }
}
// Flat relational leaves: omit collection members; optional Rect has an
// explicit presence column.
template <class T, class F> void leaves(T &v, const std::string &prefix, F f) {
  if constexpr (Vec<T>::yes) {
  } else if constexpr (scalar<T>)
    f(prefix, v);
  else if constexpr (Opt<T>::yes) {
    bool present = bool(v);
    f(prefix + "_present", present);
    if (present && !v)
      v.emplace();
    typename Opt<T>::Item empty{};
    auto &item = v ? *v : empty;
    leaves(item, prefix, f);
    if (!present)
      v.reset();
  } else
    fields(v, [&](const char *n, auto &m) {
      leaves(m, prefix.empty() ? n : prefix + "_" + n, f);
    });
}
