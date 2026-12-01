#pragma once
#include <chrono>
#include <cstdlib>
#include <cstdio>

class WriteProbe {
    using Clock = std::chrono::steady_clock;
    bool enabled = std::getenv("NET_WRITE_STAGES") != nullptr;
    Clock::time_point previous = enabled ? Clock::now() : Clock::time_point{};
public:
    void mark(const char* phase) {
        if (!enabled) return;
        auto now = Clock::now();
        std::fprintf(stderr, "STAGE\t%s\t%.6f\n", phase,
                     std::chrono::duration<double,std::milli>(now-previous).count());
        previous = Clock::now();
    }
};
