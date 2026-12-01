#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <dlfcn.h>
#include <limits.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace {
long long stamp() {
    timespec value;
    if (clock_gettime(CLOCK_MONOTONIC, &value)) std::abort();
    return value.tv_sec * 1000000000LL + value.tv_nsec;
}

template<class Function> Function original(const char* name) {
    auto symbol = dlsym(RTLD_NEXT, name);
    if (!symbol) std::abort();
    return reinterpret_cast<Function>(symbol);
}

const char* target(int fd) {
    if (fd <= 2) return nullptr;
    const char* db = std::getenv("EDADB_DB_PATH");
    if (!db) return nullptr;
    char desc[56], name[PATH_MAX];
    std::snprintf(desc, sizeof(desc), "/proc/self/fd/%d", fd);
    auto size = readlink(desc, name, sizeof(name)-1);
    if (size <= 0 || size == sizeof(name)-1) return nullptr;
    name[size] = 0;
    if (std::strcmp(name, db)==0) return "main";
    size_t len = std::strlen(db);
    if (!std::strncmp(name, db, len) && !std::strcmp(name+len, ".wal")) return "wal";
    return nullptr;
}

void record(const char* call, const char* file, long long start, long long end, long long value) {
    char line[180];
    int size = std::snprintf(line,sizeof(line),"SAVE_IO\t%s\t%s\t%ld\t%lld\t%lld\t%lld\n",
                             call,file,syscall(SYS_gettid),start,end,value);
    if (size <= 0 || size >= int(sizeof(line)) || syscall(SYS_write,2,line,size)!=size) std::abort();
}

template<class Operation> auto measured(const char* call,int fd,Operation invoke) {
    const int old_errno=errno;
    auto file=target(fd);
    errno=old_errno;
    if (!file) return invoke();
    auto start=stamp();
    auto result=invoke();
    auto saved=errno;
    record(call,file,start,stamp(),result);
    errno=saved;
    return result;
}
}

extern "C" int fsync(int fd) {
    static auto real=original<decltype(&fsync)>("fsync");
    return measured("fsync",fd,[&]{return real(fd);});
}
extern "C" int fdatasync(int fd) {
    static auto real=original<decltype(&fdatasync)>("fdatasync");
    return measured("fdatasync",fd,[&]{return real(fd);});
}
extern "C" ssize_t pwrite(int fd,const void* buf,size_t count,off_t offset) {
    static auto real=original<decltype(&pwrite)>("pwrite");
    return measured("pwrite",fd,[&]{return real(fd,buf,count,offset);});
}
extern "C" ssize_t write(int fd,const void* buf,size_t count) {
    static auto real=original<decltype(&write)>("write");
    return measured("write",fd,[&]{return real(fd,buf,count);});
}
extern "C" void edadb_profile_boundary(const char* op,const char* name,int enter) {
    if (op && !std::strcmp(op,"write") && (!std::strcmp(name,"init") || !std::strcmp(name,"adapter.transaction.commit")
                                            || !std::strcmp(name,"command"))) {
        auto now=stamp();
        record("boundary",name,now,now,enter);
    }
}
