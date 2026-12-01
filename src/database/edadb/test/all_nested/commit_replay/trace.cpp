#include <array>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <dlfcn.h>
#include <execinfo.h>
#include <fcntl.h>
#include <limits.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace {
using Ns = long long;
struct Event {
    const char *name, *phase;
    long tid, flags, mode;
    Ns offset, bytes, start, end, cpu;
};
std::array<Event,512> events{};
size_t used=0, payload_size=0;
unsigned char payload[12*1024*1024];
const char* phase="outside";
const char* dump=nullptr;
const char* path=nullptr;
long owner=0;
Ns commit_wall, commit_cpu;
bool active=false, finished=false;

Ns now(clockid_t clock=CLOCK_MONOTONIC) {
    timespec time;
    if (clock_gettime(clock,&time)) std::abort();
    return time.tv_sec*1000000000LL+time.tv_nsec;
}
template<class Fn> Fn next(const char* name) {
    auto p=dlsym(RTLD_NEXT,name);
    if (!p) std::abort();
    return reinterpret_cast<Fn>(p);
}
void add(Event e) {
    if (used==events.size() || e.tid!=owner) std::abort();
    events[used++]=e;
}
bool target(int fd) {
    if (!active || fd<=2) return false;
    char link[64], name[PATH_MAX];
    std::snprintf(link,sizeof(link),"/proc/self/fd/%d",fd);
    auto n=readlink(link,name,sizeof(name)-1);
    if (n<0) return false;
    name[n]=0;
    if (!std::strcmp(path,name)) return true;
    if (!std::strncmp(name,path,std::strlen(path)) && !std::strcmp(name+std::strlen(path),".wal")) std::abort();
    return false;
}
template<class Fn> auto io(const char* op,int fd,const void* buf,size_t len,Ns offset,Fn real) {
    auto saved=errno;
    bool match=target(fd);
    errno=saved;
    if (!match) return real();
    struct stat meta;
    if (fstat(fd,&meta)) std::abort();
    int flags=fcntl(fd,F_GETFL);
    auto tid=syscall(SYS_gettid);
    auto begin=now(), cpu=now(CLOCK_THREAD_CPUTIME_ID);
    auto result=real();
    auto finish=now();
    auto spent=now(CLOCK_THREAD_CPUTIME_ID)-cpu;
    saved=errno;
    if (result<0 || size_t(result)!=len || flags<0) std::abort();
    add({op,phase,tid,flags,meta.st_mode&0777,offset,result,begin,finish,spent});
    if (dump && buf) {
        if (len>sizeof(payload)-payload_size) std::abort();
        std::memcpy(payload+payload_size,buf,len);
        payload_size+=len;
    }
    if (dump && !buf) {
        void* frames[32];
        auto count=backtrace(frames,32);
        std::fprintf(stderr,"CR_STACK\t%s\n",phase);
        backtrace_symbols_fd(frames,count,2);
        std::fprintf(stderr,"CR_STACK_END\n");
    }
    errno=saved;
    return result;
}
template<class Fn> void span(const char* name,Fn fn) {
    if (!active || std::strcmp(phase,"commit")) { fn(); return; }
    auto start=now(),cpu=now(CLOCK_THREAD_CPUTIME_ID);
    fn();
    auto finish=now();
    add({name,phase,syscall(SYS_gettid),0,0,0,0,start,finish,now(CLOCK_THREAD_CPUTIME_ID)-cpu});
}
}

extern "C" ssize_t pwrite(int fd,const void* data,size_t len,off_t offset) {
    static auto real=next<decltype(&pwrite)>("pwrite");
    return io("pwrite",fd,data,len,offset,[&]{return real(fd,data,len,offset);});
}
extern "C" ssize_t write(int fd,const void* data,size_t len) {
    static auto real=next<decltype(&write)>("write");
    return io("write",fd,data,len,-1,[&]{return real(fd,data,len);});
}
extern "C" int fsync(int fd) {
    static auto real=next<decltype(&fsync)>("fsync");
    return io("fsync",fd,nullptr,0,-1,[&]{return real(fd);});
}
extern "C" int fdatasync(int fd) {
    static auto real=next<decltype(&fdatasync)>("fdatasync");
    return io("fdatasync",fd,nullptr,0,-1,[&]{return real(fd);});
}
extern "C" void checkpoint(void*) asm("_ZN6duckdb26SingleFileCheckpointWriter16CreateCheckpointEv");
extern "C" void checkpoint(void* self) {
    static auto real=next<decltype(&checkpoint)>("_ZN6duckdb26SingleFileCheckpointWriter16CreateCheckpointEv");
    span("checkpoint",[&]{real(self);});
}
extern "C" void table(void*,void*,void*) asm("_ZN6duckdb9DataTable10CheckpointERNS_15TableDataWriterERNS_10SerializerE");
extern "C" void table(void* self,void* writer,void* serializer) {
    static auto real=next<decltype(&table)>("_ZN6duckdb9DataTable10CheckpointERNS_15TableDataWriterERNS_10SerializerE");
    span("table",[&]{real(self,writer,serializer);});
}
extern "C" void edadb_profile_boundary(const char* op,const char* name,int enter) {
    if (!op || std::strcmp(op,"write")) return;
    if (!std::strcmp(name,"command")) {
        if (enter) {
            if (active || finished) std::abort();
            owner=syscall(SYS_gettid);
            path=std::getenv("EDADB_DB_PATH");
            dump=std::getenv("CR_PAYLOAD");
            active=true;
        } else {
            active=false;
            finished=true;
        }
    } else if (!std::strcmp(name,"init")) phase=enter?"init":"other";
    else if (!std::strcmp(name,"adapter.transaction.commit")) {
        if (enter) {
            phase="commit"; commit_wall=now(); commit_cpu=now(CLOCK_THREAD_CPUTIME_ID);
        } else {
            auto end=now();
            add({"commit",phase,owner,0,0,0,0,commit_wall,end,now(CLOCK_THREAD_CPUTIME_ID)-commit_cpu});
            phase="after";
        }
    }
}
__attribute__((destructor)) static void emit() {
    if (!finished) return;
    for (size_t index=0;index<used;++index) {
        auto& e=events[index];
        std::fprintf(stderr,"CR\t%s\t%s\t%ld\t%ld\t%ld\t%lld\t%lld\t%lld\t%lld\t%lld\n",
                     e.name,e.phase,e.tid,e.flags,e.mode,e.offset,e.bytes,e.start,e.end,e.cpu);
    }
    if (dump) {
        auto output=std::fopen(dump,"wbx");
        if (!output || std::fwrite(payload,1,payload_size,output)!=payload_size || std::fclose(output)) std::abort();
    }
}
