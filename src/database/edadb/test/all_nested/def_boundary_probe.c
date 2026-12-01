#define _GNU_SOURCE
#define USE_TCL_STUBS
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <tcl.h>
#include <time.h>
#include <unistd.h>

static long long now_ns(void)
{
    struct timespec stamp;
    if (clock_gettime(CLOCK_MONOTONIC, &stamp)) abort();
    return stamp.tv_sec * 1000000000LL + stamp.tv_nsec;
}

static _Thread_local struct {
    FILE *stream;
    long long enter, leave;
    char mode[8];
    unsigned writes;
    int failed;
} target;

static FILE *open_stream(const char *symbol, const char *path, const char *mode)
{
    FILE *(*real_open)(const char *, const char *) = dlsym(RTLD_NEXT, symbol);
    const char *name = getenv("DEF_BOUNDARY_TARGET");
    if (!name || strcmp(name, path)) return real_open(path, mode);
    if (target.stream) abort();
    snprintf(target.mode, sizeof(target.mode), "%s", mode);
    target.enter = now_ns();
    target.stream = real_open(path, mode);
    target.leave = now_ns();
    if (!target.stream) target.failed = 1;
    return target.stream;
}

FILE *fopen(const char *path, const char *mode) { return open_stream("fopen", path, mode); }
FILE *fopen64(const char *path, const char *mode) { return open_stream("fopen64", path, mode); }

int fclose(FILE *stream)
{
    int (*real_close)(FILE *) = dlsym(RTLD_NEXT, "fclose");
    if (stream != target.stream) return real_close(stream);
    int error = ferror(stream);
    long long enter = now_ns();
    int result = real_close(stream);
    int saved = errno;
    long long leave = now_ns();
    target.stream = NULL;
    target.failed |= error || result;
    target.writes += !strcmp(target.mode, "w+");
    dprintf(2, "DEF_STREAM\t%s\t%lld\t%lld\t%lld\t%lld\t%d\t%d\n",
            target.mode, target.enter, target.leave, enter, leave, error, result);
    errno = saved;
    return result;
}

static int sync_fd(const char *symbol, int descriptor)
{
    int (*real_sync)(int) = dlsym(RTLD_NEXT, symbol);
    long long enter = now_ns();
    int result = real_sync(descriptor);
    int saved = errno;
    long long leave = now_ns();
    char proc[64], path[4096];
    snprintf(proc, sizeof(proc), "/proc/self/fd/%d", descriptor);
    ssize_t length = readlink(proc, path, sizeof(path) - 1);
    path[length < 0 ? 0 : length] = 0;
    dprintf(2, "DEF_IO\t%s\t%lld\t%lld\t%d\t%s\n", symbol, enter, leave, result, path);
    errno = saved;
    return result;
}

int fsync(int descriptor) { return sync_fd("fsync", descriptor); }
int fdatasync(int descriptor) { return sync_fd("fdatasync", descriptor); }

static int check_syscall(Tcl_Interp *interp, const char *op)
{
    Tcl_SetObjResult(interp, Tcl_ObjPrintf("%s: %s", op, strerror(errno)));
    return TCL_ERROR;
}

static int publish(ClientData data, Tcl_Interp *interp, int count, Tcl_Obj *const args[])
{
    (void)data;
    (void)args;
    if (count != 1 || target.failed || target.stream || target.writes != 2) {
        Tcl_SetObjResult(interp, Tcl_NewStringObj("expected two clean native write closes before publish", -1));
        return TCL_ERROR;
    }
    const char *temp = getenv("DEF_BOUNDARY_TARGET");
    const char *final = getenv("OUTPUT_DEF");
    const char *folder = getenv("TMPDIR");
    int descriptor = open(temp, O_RDWR | O_NOFOLLOW | O_CLOEXEC);
    if (descriptor < 0) return check_syscall(interp, "reopen temp");
    int result = fsync(descriptor);
    int saved = errno;
    int closed = close(descriptor);
    if (result) { errno = saved; return check_syscall(interp, "fsync temp"); }
    if (closed) return check_syscall(interp, "close temp");
    long long enter = now_ns();
    result = rename(temp, final);
    saved = errno;
    dprintf(2, "DEF_IO\trename\t%lld\t%lld\t%d\t%s\n", enter, now_ns(), result, final);
    if (result) { errno = saved; return check_syscall(interp, "rename"); }
    descriptor = open(folder, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (descriptor < 0) return check_syscall(interp, "open directory");
    result = fsync(descriptor);
    saved = errno;
    closed = close(descriptor);
    if (result) { errno = saved; return check_syscall(interp, "fsync directory"); }
    if (closed) return check_syscall(interp, "close directory");
    return TCL_OK;
}

static int stamp(ClientData data, Tcl_Interp *interp, int count, Tcl_Obj *const args[])
{
    (void)data;
    (void)count;
    (void)args;
    Tcl_SetObjResult(interp, Tcl_NewWideIntObj(now_ns()));
    return TCL_OK;
}

int Defboundary_Init(Tcl_Interp *interp)
{
    if (!Tcl_InitStubs(interp, "8.6", 0)) return TCL_ERROR;
    Tcl_CreateObjCommand(interp, "def_boundary_publish", publish, NULL, NULL);
    Tcl_CreateObjCommand(interp, "def_boundary_ns", stamp, NULL, NULL);
    return TCL_OK;
}
