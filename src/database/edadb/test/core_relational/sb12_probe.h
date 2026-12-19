#pragma once
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdint>
#include <string>
#include <string_view>
#include <thread>

namespace sb12 {
using Clock = std::chrono::steady_clock;
enum Stage { Outside, Adapter, Core, Statement, Column, Bind, Step, Reset, Flush, Open, Key, Compare, Child, Count };
inline constexpr const char* names[] = {
    "outside", "adapter", "core", "statement", "column", "bind", "step", "reset", "flush", "open",
    "capture_key", "compare_fk", "child_op"
};
alignas(64) inline std::atomic<Stage> active{Outside};
alignas(64) inline std::atomic<bool> done{false};
alignas(64) inline uint64_t hits[Count]{};
alignas(64) inline uint64_t calls[Count]{};

struct Scope {
    Stage previous;
    explicit Scope(Stage next) : previous(active.load(std::memory_order_relaxed)) {
        ++calls[next];
        active.store(next, std::memory_order_relaxed);
        std::atomic_signal_fence(std::memory_order_seq_cst);
    }
    ~Scope() {
        std::atomic_signal_fence(std::memory_order_seq_cst);
        active.store(previous, std::memory_order_relaxed);
    }
};

struct Sampler {
    std::thread worker;
    Sampler() {
        done.store(false);
        worker = std::thread([] {
            uint32_t seed = 7919;
            while (!done.load(std::memory_order_relaxed)) {
                ++hits[active.load(std::memory_order_relaxed)];
                seed = seed * 1664525u + 1013904223u;
                std::this_thread::sleep_for(std::chrono::microseconds(125 + (seed >> 22) % 251));
            }
        });
    }
    ~Sampler() {
        done.store(true);
        worker.join();
        for (int index = Adapter; index < Count; ++index) {
            if (index >= Key && !calls[index]) continue;
            std::fprintf(stderr, "SB_SAMPLE\t%s\t%lu\t%lu\n", names[index], hits[index], calls[index]);
        }
    }
};

struct Timer {
    const char* label;
    const char* detail;
    Clock::time_point start;
    explicit Timer(const char* label, const char* detail = "-") : label(label), detail(detail), start(Clock::now()) {}
    ~Timer() {
        const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
        std::fprintf(stderr, "SB_TIME\t%s\t%ld\t%s\n", label, static_cast<long>(elapsed), detail);
    }
};
}
