#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <memory>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace idb {
class IdbInstance;
class IdbNet;
class IdbRegularWire;
class IdbRegularWireSegment;
namespace edadb_adapter { class NetPinRef; class RegularWireViaRef; }
}

namespace edadb { template <typename T> class Shadow; }

namespace sb12_stops {

using Clock = std::chrono::steady_clock;
using Instance = edadb::Shadow<idb::IdbInstance>;
using Net = edadb::Shadow<idb::IdbNet>;
using Wire = edadb::Shadow<idb::IdbRegularWire>;
using Segment = edadb::Shadow<idb::IdbRegularWireSegment>;

inline long long ns(Clock::duration duration)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(duration).count();
}

inline std::string_view mode()
{
    static const char* value = std::getenv("SB12_STOP");
    return value ? value : "";
}

inline bool stopAtInstance() { return mode().substr(0, 4) == "inst"; }

inline size_t refs = 0;
inline size_t io = 0;
inline size_t wires = 0, segments = 0, vias = 0, virtual_points = 0, points = 0;
inline constexpr bool routed = false;
inline size_t pin_digest = 0;
inline constexpr bool verify_fields = SB12_VERIFY_FIELDS;

template <typename Value>
inline void keepDecoded(const Value& value)
{
    asm volatile("" : : "m"(value) : "memory");
}

template <typename Ref>
void consumePin(const Ref& ref)
{
    if constexpr (verify_fields) {
        pin_digest = pin_digest * 1000003 + ref._order_sd;
        pin_digest = pin_digest * 1000003 + std::hash<std::string>{}(ref.instance_name);
        pin_digest = pin_digest * 1000003 + std::hash<std::string>{}(ref.pin_name);
    } else {
        keepDecoded(ref);
    }
}

template <typename Store, int Stop>
struct FamilySample {
    static constexpr bool instance = std::is_same_v<Store, Instance>;
    size_t count = 0;
    size_t digest = 0;
    Clock::time_point start, loaded, sorted;

    bool observe(const Store& row)
    {
        ++count;
        if constexpr (Stop == 0) return true;
        if constexpr (verify_fields) {
            digest = digest * 1000003 + row._order_sd;
            if constexpr (instance) {
                digest = digest * 1000003 + std::hash<std::string>{}(row._name_sd);
                digest = digest * 1000003 + std::hash<std::string>{}(row._cell_master_name_sd);
            } else {
                digest = digest * 1000003 + std::hash<std::string>{}(row._net_name_sd);
            }
        } else if constexpr (Stop == 1) {
            keepDecoded(row);
        }
        if constexpr (!instance && !routed) return row._wire_list_sd.empty();
        return true;
    }

    template <typename Rows>
    bool report(const Rows& rows, Clock::time_point end) const
    {
        const bool ordered = Stop >= 3 && std::is_sorted(rows.begin(), rows.end(),
            [](const auto& left, const auto& right) { return left.first < right.first; });
        std::fprintf(stderr, "\nM9_STOP\t%s\t%d\t%zu\t%zu\t%zu\t%zu\t%zu\t%d\t%lld\t%lld\t%lld\t%s\n",
                     instance ? "Instance" : "Net", Stop, count, digest, refs, io, pin_digest,
                     int(ordered), ns(loaded - start), ns(sorted - loaded), ns(end - sorted),
                     verify_fields ? "verify" : "perf");
        if constexpr (!instance && routed)
            std::fprintf(stderr, "\nM9_ROUTE\t%zu\t%zu\t%zu\t%zu\t%zu\n", wires, segments, vias, virtual_points, points);
        return (Stop < 3 || ordered) && (Stop < 2 || rows.size() == count);
    }
};

template <typename Store, typename Run>
bool selectStop(Run run)
{
    if constexpr (!std::is_same_v<Store, Instance> && !std::is_same_v<Store, Net>) {
        return run(std::integral_constant<int, -1>{});
    } else {
        const auto selected = mode();
        if ((std::is_same_v<Store, Instance> && !stopAtInstance()) || selected == "r4" || selected == "r5")
            return run(std::integral_constant<int, 4>{});
        if (selected == "pin0" || selected == "pin1") return run(std::integral_constant<int, 2>{});
        if (selected.empty()) return false;
        switch (selected.back()) {
            case '0': return run(std::integral_constant<int, 0>{});
            case '1': return run(std::integral_constant<int, 1>{});
            case '2': return run(std::integral_constant<int, 2>{});
            case '3': return run(std::integral_constant<int, 3>{});
            default: return false;
        }
    }
}

template <typename Function>
void post(const char* name, Function operation)
{
    const auto start = Clock::now();
    operation();
    const auto elapsed = ns(Clock::now() - start);
    std::fprintf(stderr, "\nM9_POST\t%s\t%lld\n", name, elapsed);
}

}
