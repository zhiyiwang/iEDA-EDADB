#include "duckdb.hpp"
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <fcntl.h>
#include <sys/resource.h>
#include <unistd.h>

namespace {
using Ns = long long;

Ns now(clockid_t clock) {
    timespec value;
    if (clock_gettime(clock, &value)) std::abort();
    return value.tv_sec * 1000000000LL + value.tv_nsec;
}

struct Stamp {
    Ns wall, cpu, queue, voluntary, preempted;
};

Stamp stamp(bool entering) {
    auto wall = entering ? 0 : now(CLOCK_MONOTONIC);
    auto cpu = entering ? 0 : now(CLOCK_THREAD_CPUTIME_ID);
    char data[128]{};
    int file = open("/proc/thread-self/schedstat", O_RDONLY | O_CLOEXEC);
    Ns queue;
    if (file < 0 || read(file, data, sizeof(data) - 1) <= 0 || close(file)
        || std::sscanf(data, "%*s %lld", &queue) != 1) std::abort();
    rusage usage;
    if (getrusage(RUSAGE_THREAD, &usage)) std::abort();
    if (entering) {
        cpu = now(CLOCK_THREAD_CPUTIME_ID);
        wall = now(CLOCK_MONOTONIC);
    }
    return {wall, cpu, queue, usage.ru_nvcsw, usage.ru_nivcsw};
}

template<class Func>
Func next(const char *name) {
    auto func = reinterpret_cast<Func>(dlsym(RTLD_NEXT, name));
    if (!func) std::abort();
    return func;
}

void emit(const char *kind, Stamp start, Stamp end, int fd, int result, const char *path) {
    std::fprintf(stderr, "COMMIT_EVENT\t%s\t%d\t%lld\t%lld\t%lld\t%lld\t%lld\t%lld\t%d\t%d\t%s\n",
                 kind, gettid(), start.wall, end.wall, end.cpu - start.cpu, end.queue - start.queue,
                 end.voluntary - start.voluntary, end.preempted - start.preempted, fd, result, path);
}

int timed_sync(const char *name, int (*real)(int), int fd) {
    const int incoming = errno;
    char link[64], path[4096]{};
    std::snprintf(link, sizeof(link), "/proc/self/fd/%d", fd);
    if (readlink(link, path, sizeof(path) - 1) < 0) std::strcpy(path, "?");
    auto start = stamp(true);
    errno = incoming;
    int result = real(fd);
    const int saved = errno;
    auto end = stamp(false);
    emit(name, start, end, fd, result, path);
    errno = saved;
    return result;
}
}

extern "C" int fsync(int fd) {
    static auto real = next<int (*)(int)>("fsync");
    return timed_sync("fsync", real, fd);
}

extern "C" int fdatasync(int fd) {
    static auto real = next<int (*)(int)>("fdatasync");
    return timed_sync("fdatasync", real, fd);
}

extern "C" void edadb_profile_boundary(const char *op, const char *stage, int entering) {
    if (!std::strcmp(op, "write") && (!std::strcmp(stage, "schema.commit")
                                      || !std::strcmp(stage, "adapter.transaction.commit"))) {
        std::fprintf(stderr, "COMMIT_BOUND\t%s\t%d\t%d\t%lld\n", stage, entering, gettid(), now(CLOCK_MONOTONIC));
    }
}

namespace duckdb {
unique_ptr<MaterializedQueryResult> Connection::Query(const string &sql) {
    using Query = unique_ptr<MaterializedQueryResult> (*)(Connection *, const string &);
    static auto real = next<Query>("_ZN6duckdb10Connection5QueryERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEE");
    if (sql != "COMMIT;") return real(this, sql);
    auto start = stamp(true);
    auto result = real(this, sql);
    auto end = stamp(false);
    emit("Query(COMMIT;)", start, end, -1, !result || result->HasError(), "-");
    return result;
}
}
