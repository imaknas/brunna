/* The git broker's ref guard (docs/design/git-broker.md, "Slice 5d"): the reference-transaction hook of every git the
 * broker runs in a switched-on project's own repo. Git runs it at each phase of a ref transaction with the updates on
 * stdin, one per line: "<old> <new> <ref>". In the prepared phase it refuses (exit 1, which aborts the whole
 * transaction) an update of a protected ref, and of any ref whose name holds a byte >= 0x80 (APFS folds Unicode: a
 * long-s spelling of master rewinds master, measured). Its other phases pass.
 *
 * The broker sets, as -c pairs of each git it runs after the request's own (git hands them to a hook in
 * GIT_CONFIG_PARAMETERS; the last of a key counts; a request can't set them: such a -c is refused, and so is its own
 * GIT_CONFIG_PARAMETERS):
 *   refguard.protected  the protected refs, separated by commas. Unset or empty: every update is refused
 *   refguard.land       "<old> <new> <ref>": the one update land's own fast-forward may write (its old value as
 *                       land read it, or zeros: a composed merge names none)
 *   refguard.memory     "1" in the memory checkout: refs/heads/agent-memory may move there
 * A name is compared folded to ASCII lower case, whole (refs/ included). An update whose folded name equals an existing
 * ref's spelled otherwise is refused too (the volume would write that ref: another session's branch, say); the
 * existing refs are listed once, by `git for-each-ref`, run directly (no shell: the exec guard allows git only). It
 * prints the refusal on stderr. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#define MAX_LINE 8192
#define MAX_LIST 8192

static void fold(char *s) {
    for (; *s; s++)
        if (*s >= 'A' && *s <= 'Z')
            *s = (char)(*s - 'A' + 'a');
}

/* The last value of key in GIT_CONFIG_PARAMETERS ('key'='value' 'key2'='value2', a quote in either written '\''),
 * copied into out (at most cap - 1 bytes); 0 when it isn't there or is too long. */
static int param(const char *key, char *out, size_t cap) {
    const char *p = getenv("GIT_CONFIG_PARAMETERS");
    int found = 0;
    static char k[MAX_LIST + 1], v[MAX_LIST + 1];
    while (p && *p) {
        while (*p == ' ')
            p++;
        if (!*p)
            break;
        char *bufs[2] = {k, v};
        for (int part = 0; part < 2; part++) {
            size_t n = 0;
            if (*p != '\'')
                return found;
            p++;
            for (;;) {
                if (!*p)
                    return found;
                if (*p == '\'') {
                    /* git closes the quote, writes \X for a few characters (\' and \!), and opens it again */
                    if (p[1] == '\\' && p[2] && p[3] == '\'') {
                        if (n >= MAX_LIST)
                            return 0;   /* too long to read whole: nothing is taken from it */
                        bufs[part][n++] = p[2];
                        p += 4;
                        continue;
                    }
                    p++;
                    break;
                }
                if (n >= MAX_LIST)
                    return 0;
                bufs[part][n++] = *p;
                p++;
            }
            bufs[part][n] = '\0';
            if (part == 0) {
                if (*p != '=')
                    return found;
                p++;
            }
        }
        fold(k);
        if (strcmp(k, key) == 0 && strlen(v) < cap) {
            strcpy(out, v);
            found = 1;
        }
    }
    return found;
}

#define MAX_REFS (1 << 20)
static char refs[MAX_REFS + 1];   /* every existing ref's name, each followed by a newline */
static int refs_read = -1;        /* -1 not yet, 0 failed, 1 read */

static int read_refs(void) {
    int fd[2];
    if (pipe(fd) != 0)
        return 0;
    pid_t pid = fork();
    if (pid < 0)
        return 0;
    if (pid == 0) {
        dup2(fd[1], 1);
        close(fd[0]);
        close(fd[1]);
        char *argv[] = {"git", "for-each-ref", "--format=%(refname) %(objectname)", NULL};
        execvp("git", argv);
        _exit(127);
    }
    close(fd[1]);
    size_t n = 0;
    ssize_t r;
    while ((r = read(fd[0], refs + n, MAX_REFS - n)) > 0)
        n += (size_t)r;
    close(fd[0]);
    int st = 0;
    waitpid(pid, &st, 0);
    refs[n] = '\0';
    return r == 0 && n < MAX_REFS && WIFEXITED(st) && WEXITSTATUS(st) == 0;
}

/* An existing ref spelled otherwise than raw whose folded name is folded (0 when none, or when raw itself exists).
 * Each listed line is "<refname> <objectname>". */
static int aliased(const char *raw, const char *folded) {
    static char one[MAX_LINE + 2];
    const char *p = refs;
    int other = 0;
    while (*p) {
        const char *end = strchr(p, '\n');
        size_t len = end ? (size_t)(end - p) : strlen(p);
        const char *sp = memchr(p, ' ', len);
        if (sp)
            len = (size_t)(sp - p);
        if (len <= MAX_LINE) {
            memcpy(one, p, len);
            one[len] = '\0';
            if (strcmp(one, raw) == 0)
                return 0;
            fold(one);
            if (strcmp(one, folded) == 0)
                other = 1;
        }
        if (!end)
            break;
        p = end + 1;
    }
    return other;
}

/* land's line "<old> <new> <ref>" against an update's: the same new value and ref, and the old value either land's or
 * all zeros (a composed merge writes its ref without naming the old value; land checked the fast-forward from old). */
/* The ref's current value, as listed, equal to old (its first n bytes). */
static int current_is(const char *ref, const char *old, size_t n) {
    size_t rl = strlen(ref);
    const char *p = refs;
    while (*p) {
        const char *end = strchr(p, '\n');
        size_t len = end ? (size_t)(end - p) : strlen(p);
        if (len == rl + 1 + n && strncmp(p, ref, rl) == 0 && p[rl] == ' ' && strncmp(p + rl + 1, old, n) == 0)
            return 1;
        if (!end)
            break;
        p = end + 1;
    }
    return 0;
}

static int land_matches(const char *land, const char *line) {
    const char *l1 = strchr(land, ' '), *u1 = strchr(line, ' ');
    if (!l1 || !u1 || strcmp(l1, u1) != 0)
        return 0;
    size_t n = (size_t)(u1 - line);
    if ((size_t)(l1 - land) == n && strncmp(land, line, n) == 0)
        return 1;
    for (size_t i = 0; i < n; i++)
        if (line[i] != '0')
            return 0;
    /* zeros (a composed merge names no old value): the compare-and-swap here, against the ref as it is now (the ref is
     * locked in the prepared phase, so it can't move between this look and the write) */
    const char *l2 = strchr(l1 + 1, ' ');
    return n > 0 && l2 && refs_read == 1 && current_is(l2 + 1, land, (size_t)(l1 - land));
}

static int listed(const char *list, const char *name) {
    size_t n = strlen(name);
    const char *p = list;
    while (*p) {
        const char *end = strchr(p, ',');
        size_t len = end ? (size_t)(end - p) : strlen(p);
        if (len == n && strncmp(p, name, n) == 0)
            return 1;
        if (!end)
            break;
        p = end + 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    static char line[MAX_LINE + 2], list[MAX_LIST + 1], name[MAX_LINE + 2], landv[MAX_LINE + 2], memv[8];
    const char *state = argc > 1 ? argv[1] : "";
    int prepared = strcmp(state, "prepared") == 0;
    int has_list = param("refguard.protected", list, sizeof list) && *list;
    const char *land = param("refguard.land", landv, sizeof landv) ? landv : NULL;
    const char *memory = param("refguard.memory", memv, sizeof memv) ? memv : NULL;
    int refused = 0;
    if (prepared && !has_list) {
        fprintf(stderr, "the platform's ref guard has no list of protected refs; nothing is written\n");
        refused = 1;
    }
    fold(list);
    while (fgets(line, sizeof line, stdin)) {
        if (!prepared || refused)
            continue;   /* read everything: git writes all the lines before it waits for the exit */
        size_t len = strlen(line);
        if (len && line[len - 1] == '\n')
            line[--len] = '\0';
        else if (len >= MAX_LINE) {
            fprintf(stderr, "the platform's ref guard got a line too long to check; nothing is written\n");
            refused = 1;
            continue;
        }
        const char *sp1 = strchr(line, ' ');
        const char *sp2 = sp1 ? strchr(sp1 + 1, ' ') : NULL;
        if (!sp2 || !sp2[1]) {
            fprintf(stderr, "the platform's ref guard couldn't read an update; nothing is written\n");
            refused = 1;
            continue;
        }
        strcpy(name, sp2 + 1);
        if (refs_read < 0)
            refs_read = read_refs();
        int wide = 0;
        for (const unsigned char *c = (const unsigned char *)name; *c; c++)
            if (*c >= 0x80)
                wide = 1;
        if (wide) {
            fprintf(stderr, "the platform refuses a ref name that isn't plain ASCII (%s); nothing is written\n", name);
            refused = 1;
            continue;
        }
        char raw[sizeof name];
        strcpy(raw, name);
        fold(name);
        if (!refs_read) {
            fprintf(stderr, "the platform's ref guard couldn't list the refs; nothing is written\n");
            refused = 1;
            continue;
        }
        if (aliased(raw, name)) {
            fprintf(stderr, "the platform refuses %s: another ref has the same name in another case, which this volume "
                            "would write instead; nothing is written\n", raw);
            refused = 1;
            continue;
        }
        if (!listed(list, name))
            continue;
        if (land && land_matches(land, line))
            continue;
        if (memory && strcmp(memory, "1") == 0 && strcmp(name, "refs/heads/agent-memory") == 0)
            continue;
        fprintf(stderr, "the platform refuses this write to %s (%s): only its own land moves the default branch, and "
                        "only the memory checkout its notes; nothing is written\n", sp2 + 1, line);
        refused = 1;
    }
    return refused;
}
