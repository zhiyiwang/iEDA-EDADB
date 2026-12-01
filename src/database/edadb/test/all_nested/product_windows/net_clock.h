#pragma once
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>

namespace net_clock {
using Clock = std::chrono::steady_clock;
inline thread_local bool active = false;
inline thread_local std::array<long long, 6> ns{}, calls{};
struct Timer {
    int slot;
    Clock::time_point start;
    explicit Timer(int index) : slot(active ? index : -1) { if (slot >= 0) start = Clock::now(); }
    ~Timer() {
        if (slot < 0) return;
        ns.at(slot) += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
        ++calls.at(slot);
    }
};
struct Session {
    Session() { active = std::getenv("PW_NET_CLOCK"); ns = {}; calls = {}; }
    ~Session() {
        if (active) for (size_t index = 0; index < ns.size(); ++index)
            std::fprintf(stderr, "NET_CLOCK\t%zu\t%lld\t%lld\n", index, calls[index], ns[index]);
        active = false;
    }
};
}
