/* Android 输入引擎所需的六个 NDK Looper 接口。每个线程各自拥有一个 epoll。 */
#include <android/looper.h>
#include <errno.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/epoll.h>
#include <unistd.h>

struct watch {
    int fd, ident, pending;
    uint64_t seq;
    ALooper_callbackFunc callback;
    void *data;
    struct watch *next;
};

struct ALooper {
    int epfd, opts;
    atomic_uint refs;
    pthread_mutex_t lock;
    struct watch *head;
    uint64_t seq;
};

static pthread_key_t key;
static pthread_once_t once = PTHREAD_ONCE_INIT;
static int key_error;

void ALooper_acquire(ALooper *l)
{
    if (l)
        atomic_fetch_add_explicit(&l->refs, 1, memory_order_relaxed);
}

void ALooper_release(ALooper *l)
{
    if (!l || atomic_fetch_sub_explicit(&l->refs, 1, memory_order_acq_rel) != 1)
        return;
    if (l->epfd >= 0) close(l->epfd);
    while (l->head) {
        struct watch *w = l->head;
        l->head = w->next;
        free(w); /* 被监听的 fd 属于调用方。 */
    }
    pthread_mutex_destroy(&l->lock);
    free(l);
}

static void release_thread_ref(void *ptr)
{
    ALooper_release(ptr);
}

static void init_key(void)
{
    key_error = pthread_key_create(&key, release_thread_ref);
}

ALooper *ALooper_prepare(int opts)
{
    if (pthread_once(&once, init_key) || key_error)
        return NULL;
    ALooper *l = pthread_getspecific(key);
    if (l)
        return l;
    l = calloc(1, sizeof(*l));
    if (!l)
        return NULL;
    if (pthread_mutex_init(&l->lock, NULL)) {
        free(l);
        return NULL;
    }
    l->opts = opts;
    atomic_init(&l->refs, 1);
    l->epfd = epoll_create1(EPOLL_CLOEXEC);
    if (l->epfd < 0 || pthread_setspecific(key, l)) {
        ALooper_release(l);
        return NULL;
    }
    return l;
}

int ALooper_addFd(ALooper *l, int fd, int ident, int events, ALooper_callbackFunc cb, void *data)
{
    if (!l || fd < 0 || (!cb && (ident < 0 || !(l->opts & ALOOPER_PREPARE_ALLOW_NON_CALLBACKS))))
        return -1;
    struct watch *w = malloc(sizeof(*w));
    if (!w)
        return -1;
    pthread_mutex_lock(&l->lock);
    /* 事件携带注册序号，避免另一线程替换 fd 后分发旧事件或使用悬空指针。 */
    struct epoll_event ev = { .data.u64 = ++l->seq };
    if (events & ALOOPER_EVENT_INPUT) ev.events |= EPOLLIN;
    if (events & ALOOPER_EVENT_OUTPUT) ev.events |= EPOLLOUT;
    struct watch **slot = &l->head;
    while (*slot && (*slot)->fd != fd) slot = &(*slot)->next;
    int rc = epoll_ctl(l->epfd, *slot ? EPOLL_CTL_MOD : EPOLL_CTL_ADD, fd, &ev);
    if (rc && *slot && errno == ENOENT)
        rc = epoll_ctl(l->epfd, EPOLL_CTL_ADD, fd, &ev);
    if (!rc) {
        *w = (struct watch){ .fd = fd, .ident = ident, .seq = l->seq, .callback = cb,
                             .data = data, .next = *slot ? (*slot)->next : NULL };
        free(*slot);
        *slot = w;
    } else {
        free(w);
    }
    pthread_mutex_unlock(&l->lock);
    return rc ? -1 : 1;
}

static int remove_watch(ALooper *l, int fd, uint64_t seq)
{
    int result = 0;
    pthread_mutex_lock(&l->lock);
    for (struct watch **slot = &l->head; *slot; slot = &(*slot)->next) {
        struct watch *w = *slot;
        if (w->fd != fd || (seq && seq != w->seq)) continue;
        result = epoll_ctl(l->epfd, EPOLL_CTL_DEL, fd, NULL) ? -1 : 1;
        *slot = w->next;
        free(w);
        break;
    }
    pthread_mutex_unlock(&l->lock);
    return result;
}

int ALooper_removeFd(ALooper *l, int fd)
{
    return l ? remove_watch(l, fd, 0) : -1;
}

static int take_pending(ALooper *l, int *fd, int *events, void **data)
{
    int result = -1;
    pthread_mutex_lock(&l->lock);
    for (struct watch *w = l->head; w; w = w->next) {
        if (!w->pending) continue;
        if (fd) *fd = w->fd;
        if (events) *events = w->pending;
        if (data) *data = w->data;
        result = w->ident;
        w->pending = 0;
        break;
    }
    pthread_mutex_unlock(&l->lock);
    return result;
}

int ALooper_pollOnce(int timeout, int *fd, int *events, void **data)
{
    if (fd) *fd = 0;
    if (events) *events = 0;
    if (data) *data = NULL;
    if (pthread_once(&once, init_key) || key_error)
        return ALOOPER_POLL_ERROR;
    ALooper *l = pthread_getspecific(key);
    if (!l)
        return ALOOPER_POLL_ERROR;
    int id = take_pending(l, fd, events, data);
    if (id >= 0)
        return id;
    struct epoll_event batch[16];
    int count = epoll_wait(l->epfd, batch, 16, timeout);
    if (count < 0)
        return errno == EINTR ? ALOOPER_POLL_WAKE : ALOOPER_POLL_ERROR;
    if (!count)
        return ALOOPER_POLL_TIMEOUT;
    int result = ALOOPER_POLL_WAKE;
    for (int i = 0; i < count; ++i) {
        uint32_t mask = batch[i].events;
        int flags = 0;
        if (mask & EPOLLIN) flags |= ALOOPER_EVENT_INPUT;
        if (mask & EPOLLOUT) flags |= ALOOPER_EVENT_OUTPUT;
        if (mask & EPOLLERR) flags |= ALOOPER_EVENT_ERROR;
        if (mask & EPOLLHUP) flags |= ALOOPER_EVENT_HANGUP;
        pthread_mutex_lock(&l->lock);
        struct watch *w = l->head;
        while (w && w->seq != batch[i].data.u64) w = w->next;
        struct watch current = {0};
        if (w && w->callback)
            current = *w;
        else if (w)
            w->pending = flags;
        pthread_mutex_unlock(&l->lock);
        if (current.callback) {
            /* 回调本身可以重新注册或删除监听，不能带锁调用。 */
            if (!current.callback(current.fd, flags, current.data))
                remove_watch(l, current.fd, current.seq);
            result = ALOOPER_POLL_CALLBACK;
        }
    }
    id = take_pending(l, fd, events, data);
    return id >= 0 ? id : result;
}
