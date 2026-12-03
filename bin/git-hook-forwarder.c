/* The git broker's hook forwarder (docs/design/git-broker.md, "Step 3 build list"). Git, run by the broker under the
 * git-dir writer's profile, runs this for every hook the broker serves: core.hooksPath names a platform folder
 * holding one copy of it per hook name. The exec guard lets this one program run and no interpreter (measured, M1:
 * a script's interpreter is checked too), so it is compiled; the broker builds it when it starts.
 *
 * It does one thing: it sends the hook's name, GIT_INDEX_FILE and its arguments to the broker over the descriptor
 * pair the broker handed git (named in HOOK_FORWARDER_FDS as "<write>,<read>"), waits for one verdict byte, and exits
 * with it. Request: a 4-byte big-endian length, then NUL-terminated fields: the hook's name, "1" or "0" (whether
 * GIT_INDEX_FILE is set), its value (empty when not), then each argument. Anything unexpected exits 125, which git
 * takes as the hook refusing: a forwarder that can't reach the broker never passes a commit. It reads no stdin and
 * prints nothing; the broker speaks to the caller itself. */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define REFUSED 125
#define MAX_ARGS 8
#define MAX_FIELD 4096
#define MAX_REQUEST (MAX_FIELD * (MAX_ARGS + 3) + 16)

static int number(const char *s, const char **end) {
    long n = 0;
    if (*s < '0' || *s > '9')
        return -1;
    while (*s >= '0' && *s <= '9') {
        n = n * 10 + (*s - '0');
        if (n > 65535)
            return -1;
        s++;
    }
    *end = s;
    return (int)n;
}

static int put(char *buf, size_t *len, const char *field) {
    size_t n = strlen(field);
    if (n >= MAX_FIELD || *len + n + 1 > MAX_REQUEST)
        return -1;
    memcpy(buf + *len, field, n + 1);
    *len += n + 1;
    return 0;
}

static int write_all(int fd, const char *p, size_t n) {
    while (n > 0) {
        ssize_t w = write(fd, p, n);
        if (w < 0 && errno == EINTR)
            continue;
        if (w <= 0)
            return -1;
        p += w;
        n -= (size_t)w;
    }
    return 0;
}

int main(int argc, char **argv) {
    static char buf[MAX_REQUEST + 4];
    signal(SIGPIPE, SIG_IGN);   /* nobody reading is a refusal (125), not a death by signal */
    const char *fds = getenv("HOOK_FORWARDER_FDS"), *rest;
    int wfd, rfd;
    if (!fds || (wfd = number(fds, &rest)) < 3 || *rest != ',' || (rfd = number(rest + 1, &rest)) < 3 || *rest
        || wfd == rfd || fcntl(wfd, F_GETFD) < 0 || fcntl(rfd, F_GETFD) < 0)
        return REFUSED;
    if (argc < 1 || argc - 1 > MAX_ARGS)
        return REFUSED;
    const char *name = strrchr(argv[0], '/'), *index = getenv("GIT_INDEX_FILE");
    name = name ? name + 1 : argv[0];
    size_t len = 0;
    char *body = buf + 4;
    if (put(body, &len, name) || put(body, &len, index ? "1" : "0") || put(body, &len, index ? index : ""))
        return REFUSED;
    for (int i = 1; i < argc; i++)
        if (put(body, &len, argv[i]))
            return REFUSED;
    buf[0] = (char)(len >> 24), buf[1] = (char)(len >> 16), buf[2] = (char)(len >> 8), buf[3] = (char)len;
    if (write_all(wfd, buf, len + 4))
        return REFUSED;
    unsigned char verdict;
    for (;;) {
        ssize_t r = read(rfd, &verdict, 1);
        if (r == 1)
            return verdict;
        if (r < 0 && errno == EINTR)
            continue;
        return REFUSED;
    }
}
