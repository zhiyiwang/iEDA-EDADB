#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <dlfcn.h>
#include <string>

namespace {
long long cpu() {
    timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t)) std::abort();
    return t.tv_sec*1000000000LL+t.tv_nsec;
}
template<class Fn> Fn next(const char* name) {
    auto ptr=dlsym(RTLD_NEXT,name);
    if (!ptr) std::abort();
    return reinterpret_cast<Fn>(ptr);
}
struct Tally {
    long long write=0, calls=0;
    std::array<long long,3> scans{}, scan_calls{};
};
thread_local Tally* active=nullptr;

size_t scan_kind(void* pc) {
    struct Site { void* pc; size_t kind; };
    static thread_local std::array<Site,16> sites{};
    for (auto& site : sites) {
        if (site.pc==pc) return site.kind;
        if (site.pc) continue;
        Dl_info info{};
        const char* who=dladdr(pc,&info) && info.dli_sname ? info.dli_sname : "";
        site={pc,std::strstr(who,"DetectBestCompressionMethod")?0u:std::strstr(who,"WriteToDisk")?1u:2u};
        return site.kind;
    }
    std::abort();
}
}

extern "C" void table(void*,void*,void*) asm("_ZN6duckdb9DataTable10CheckpointERNS_15TableDataWriterERNS_10SerializerE");
extern "C" void table(void* self,void* writer,void* serializer) {
    static auto real=next<decltype(&table)>("_ZN6duckdb9DataTable10CheckpointERNS_15TableDataWriterERNS_10SerializerE");
    static auto name=next<std::string (*)(const void*)>("_ZNK6duckdb9DataTable12GetTableNameB5cxx11Ev");
    if (active) std::abort();
    auto label=name(self);
    Tally tally;
    active=&tally;
    auto start=cpu();
    real(self,writer,serializer);
    auto elapsed=cpu()-start;
    active=nullptr;
    std::fprintf(stderr,"CR_TABLE\t%s\t%lld\t%lld\t%lld",label.c_str(),elapsed,tally.calls,tally.write);
    for (size_t i=0;i<tally.scans.size();++i)
        std::fprintf(stderr,"\t%lld\t%lld",tally.scan_calls[i],tally.scans[i]);
    std::fprintf(stderr,"\n");
}
extern "C" void column(void*) asm("_ZN6duckdb22ColumnDataCheckpointer11WriteToDiskEv");
extern "C" void column(void* self) {
    static auto real=next<decltype(&column)>("_ZN6duckdb22ColumnDataCheckpointer11WriteToDiskEv");
    if (!active) { real(self); return; }
    auto start=cpu();
    real(self);
    active->write+=cpu()-start;
    ++active->calls;
}
extern "C" void scan(void*,const void*) asm("_ZN6duckdb22ColumnDataCheckpointer12ScanSegmentsERKSt8functionIFvRNS_6VectorEmEE");
extern "C" void scan(void* self,const void* callback) {
    static auto real=next<decltype(&scan)>("_ZN6duckdb22ColumnDataCheckpointer12ScanSegmentsERKSt8functionIFvRNS_6VectorEmEE");
    if (!active) { real(self,callback); return; }
    auto pc=__builtin_extract_return_addr(__builtin_return_address(0));
    size_t which=scan_kind(pc);
    auto start=cpu();
    real(self,callback);
    active->scans[which]+=cpu()-start;
    ++active->scan_calls[which];
}
