#include "builder.h"
#include "edadb_idb_init.h"
#include "edadb_idb_schema.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <memory>
#include <string_view>
#include <vector>

using Net = edadb::Shadow<idb::IdbNet>;
using Clock = std::chrono::steady_clock;

#ifdef COUNT_NET_ALLOCATIONS
#include <map>
extern "C" char __executable_start;
struct AllocationSite {
    size_t calls = 0;
    size_t bytes = 0;
};
static thread_local std::map<std::pair<const char*, uintptr_t>, AllocationSite> sites;
static thread_local const char* phase = nullptr;
static thread_local size_t allocations = 0;
static thread_local size_t requested = 0;
extern "C" void* __real__Znwm(size_t);
extern "C" void* __wrap__Znwm(size_t size) {
    if (phase) {
        const auto* current = phase;
        phase = nullptr;
        const auto caller = reinterpret_cast<uintptr_t>(__builtin_return_address(0));
        auto& site = sites[{current, caller - 1 - reinterpret_cast<uintptr_t>(&__executable_start)}];
        ++site.calls;
        site.bytes += size;
        ++allocations;
        requested += size;
        phase = current;
    }
    return __real__Znwm(size);
}
#endif

struct PendingNet {
    Net shadow;
    idb::IdbRegularWireList wires;

    bool restore(idb::edadb_adapter::NetReferences& references) {
#ifdef COUNT_NET_ALLOCATIONS
        phase = "restore";
#endif
        auto& source = shadow._wire_list_sd;
        if (std::find(source.begin(), source.end(), nullptr) != source.end()) return false;
        std::sort(source.begin(), source.end(), [](const auto* left, const auto* right) {
            return left->_vec_idx < right->_vec_idx;
        });
        for (auto* wire : source) {
            if (!wire->restore(wires.add_wire(nullptr), true, nullptr, &references)) return false;
        }
        for (auto* wire : source) delete wire;
        source.clear();
#ifdef COUNT_NET_ALLOCATIONS
        phase = "load";
#endif
        return true;
    }
};

int main(int argc, char** argv) {
    if (argc != 5) return 2;
    const std::string_view mode = argv[4];
    if (mode != "deferred" && mode != "early" && mode != "insertion") return 2;
    idb::IdbBuilder builder;
    std::vector<std::string> tech{argv[2]};
    using Helper = idb::edadb_adapter::EdadbIdbHelper;
    if (!builder.buildLef(tech, true) || !Helper::setIdbDefService(builder.buildDef(argv[3]))) return 1;
    if (idb::edadb_adapter::initReadDb(argv[1]) < 0) return 1;
    std::vector<std::pair<uint64_t, std::unique_ptr<PendingNet>>> nets;
    idb::edadb_adapter::NetReferences references;
#ifdef COUNT_NET_ALLOCATIONS
    allocations = requested = 0;
    phase = "load";
#endif
    const auto start = Clock::now();
    {
        auto reader = edadb::makeReadAllOp<Net>(edadb::ReadMode::OrderedCursor);
#ifdef EDADB_BACKEND_DUCKDB
        if (mode == "insertion" && !reader.useInsertionOrder()) return 1;
#else
        if (mode == "insertion") return 2;
#endif
        while (true) {
            auto net = std::make_unique<PendingNet>();
            const int status = edadb::readNext(reader, &net->shadow);
            if (status < 0) return 1;
            if (status == 0) break;
            if (mode == "early" && !net->restore(references)) return 1;
            nets.emplace_back(net->shadow._order_sd, std::move(net));
        }
    }
    std::stable_sort(nets.begin(), nets.end(), [](const auto& left, const auto& right) {
        return left.first < right.first;
    });
    if (mode != "early") {
        for (auto& entry : nets) if (!entry.second->restore(references)) return 1;
    }
    const auto elapsed = std::chrono::duration<double, std::milli>(Clock::now() - start);
#ifdef COUNT_NET_ALLOCATIONS
    phase = nullptr;
    const auto calls = allocations;
    const auto bytes = requested;
#endif
    if (!edadb::closeDatabase()) return 1;
    size_t wires = 0, segments = 0, points = 0, vias = 0;
    uint64_t digest = 0;
    auto mix = [&](uint64_t value) { digest = digest * 1099511628211ULL + value; };
    for (auto& entry : nets) {
        mix(entry.first);
        for (auto* wire : entry.second->wires.get_wire_list()) {
            ++wires;
            mix(wire->get_segment_list().size());
            for (auto* segment : wire->get_segment_list()) {
                if (!segment->get_layer() || segment->get_layer() != Helper::findIdbLayerByName(segment->get_layer_name())) return 1;
                ++segments;
                mix(segment->get_point_list().size());
                for (auto* point : segment->get_point_list()) {
                    ++points;
                    mix(point->get_x());
                    mix(point->get_y());
                    mix(segment->is_virtual(point));
                }
                for (auto* via : segment->get_via_list()) {
                    auto* original = Helper::findIdbViaByName(via->get_name());
                    if (!original || original == via || original->get_instance() != via->get_instance()) return 1;
                    ++vias;
                    mix(via->get_coordinate()->get_x());
                    mix(via->get_coordinate()->get_y());
                }
            }
        }
    }
#ifdef COUNT_NET_ALLOCATIONS
    for (const auto& [site, counts] : sites) {
        std::cout << "NET_SITE\t" << site.first << "\t0x" << std::hex << site.second << std::dec
                  << '\t' << counts.calls << '\t' << counts.bytes << '\n';
    }
    std::cout << "NET_NEW\t" << mode << '\t' << calls << '\t' << bytes << '\t';
#else
    std::cout << "NET_GEOMETRY\t" << mode << '\t' << elapsed.count() << '\t';
#endif
    std::cout << nets.size() << '\t'
              << wires << '\t' << segments << '\t' << points << '\t' << vias << '\t' << digest << '\n';
}
