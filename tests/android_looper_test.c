/* 仅依赖 bionic 和待测 libandroid.so，不需要输入法、词库或图形会话。 */
#undef NDEBUG
#include <android/looper.h>
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>

static int calls;

static int consume(int fd, int events, void *data)
{
    char c;
    assert(events & ALOOPER_EVENT_INPUT);
    assert(read(fd, &c, 1) == 1 && c == 'a');
    ++calls;
    if (data) {
        /* 当前回调返回 0 时不能误删刚刚替换的注册。 */
        assert(ALooper_addFd(data, fd, 42, ALOOPER_EVENT_INPUT, NULL, &calls) == 1);
        return 0;
    }
    return calls < 2;
}

static void *other_thread(void *parent)
{
    assert(ALooper_pollOnce(0, NULL, NULL, NULL) == ALOOPER_POLL_ERROR);
    ALooper *l = ALooper_prepare(0);
    assert(l && l != parent);
    int p[2];
    assert(pipe(p) == 0);
    assert(ALooper_addFd(l, p[0], 0, ALOOPER_EVENT_INPUT, NULL, NULL) == -1);
    assert(ALooper_addFd(parent, p[0], 7, ALOOPER_EVENT_INPUT, NULL, NULL) == 1);
    assert(write(p[1], "a", 1) == 1);
    close(p[1]);
    ALooper_release(parent);
    ALooper_acquire(l);
    return l;
}

static long long millis(void)
{
    struct timespec t;
    assert(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
    return (long long)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

int main(void)
{
    int p[2], fd = 3, events = 3;
    void *data = &calls;
    assert(ALooper_pollOnce(0, &fd, &events, &data) == ALOOPER_POLL_ERROR);
    assert(!fd && !events && !data);
    ALooper *l = ALooper_prepare(ALOOPER_PREPARE_ALLOW_NON_CALLBACKS);
    assert(l && ALooper_prepare(0) == l);
    assert(ALooper_pollOnce(0, NULL, NULL, NULL) == ALOOPER_POLL_TIMEOUT);
    long long start = millis();
    assert(ALooper_pollOnce(20, NULL, NULL, NULL) == ALOOPER_POLL_TIMEOUT);
    assert(millis() - start >= 19);
    assert(pipe(p) == 0);
    assert(ALooper_addFd(l, -1, 0, ALOOPER_EVENT_INPUT, NULL, NULL) == -1);
    assert(ALooper_addFd(l, p[0], -1, ALOOPER_EVENT_INPUT, NULL, NULL) == -1);
    assert(ALooper_addFd(l, p[0], ALOOPER_POLL_CALLBACK, ALOOPER_EVENT_INPUT, consume, NULL) == 1);
    assert(write(p[1], "aaaa", 4) == 4);
    for (int i = 0; i < 2; i++)
        assert(ALooper_pollOnce(1000, NULL, NULL, NULL) == ALOOPER_POLL_CALLBACK);
    assert(calls == 2 && ALooper_removeFd(l, p[0]) == 0);
    assert(ALooper_addFd(l, p[0], 0, ALOOPER_EVENT_INPUT, consume, l) == 1);
    assert(ALooper_pollOnce(1000, NULL, NULL, NULL) == ALOOPER_POLL_CALLBACK);
    assert(ALooper_pollOnce(1000, &fd, &events, &data) == 42);
    assert(fd == p[0] && (events & ALOOPER_EVENT_INPUT) && data == &calls);
    assert(ALooper_addFd(l, p[1], 0, ALOOPER_EVENT_OUTPUT, NULL, NULL) == 1);
    int a = ALooper_pollOnce(1000, NULL, NULL, NULL);
    int b = ALooper_pollOnce(1000, NULL, NULL, NULL);
    assert((a == 42 && b == 0) || (a == 0 && b == 42));
    assert(ALooper_removeFd(l, p[0]) == 1 && ALooper_removeFd(l, p[1]) == 1);
    close(p[0]);
    close(p[1]);
    pthread_t th;
    ALooper_acquire(l);
    assert(pthread_create(&th, NULL, other_thread, l) == 0);
    assert(ALooper_pollOnce(3000, &fd, &events, &data) == 7);
    assert(events & ALOOPER_EVENT_INPUT);
    void *ret;
    assert(pthread_join(th, &ret) == 0);
    assert(ALooper_removeFd(l, fd) == 1);
    assert(ALooper_addFd(ret, fd, 0, ALOOPER_EVENT_INPUT, consume, NULL) == 1);
    ALooper_release(ret);
    char c;
    assert(read(fd, &c, 1) == 1 && c == 'a');
    close(fd);
    printf("ALooper OK, page size %ld\n", sysconf(_SC_PAGESIZE));
    return 0;
}
