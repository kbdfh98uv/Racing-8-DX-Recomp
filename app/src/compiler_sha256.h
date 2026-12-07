// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <array>
#include <cstdint>
#ifdef __linux__
#include <cerrno>
#include <linux/if_alg.h>
#include <sys/socket.h>
#include <unistd.h>
#include <sys/stat.h>
#endif
namespace KartCompilerHash {
using Digest = std::array<unsigned char, 32>;
// Linux kernel SHA256 may use the host's hardware acceleration. Never use
// timestamps instead of bytes. The caller falls back to Qt if unavailable.
inline bool KernelSha256(int fd, Digest& digest) {
#ifdef __linux__
    struct stat before{}, after{};
    if (fstat(fd, &before) != 0 || !S_ISREG(before.st_mode) || before.st_size < 0) return false;
    struct Fd { int n; ~Fd() { if (n >= 0) close(n); } };
    Fd alg{socket(AF_ALG, SOCK_SEQPACKET | SOCK_CLOEXEC, 0)};
    if (alg.n < 0) return false;
    sockaddr_alg addr{};
    addr.salg_family = AF_ALG;
    constexpr char type[] = "hash", name[] = "sha256";
    for (unsigned i = 0; i < sizeof(type); ++i) addr.salg_type[i] = type[i];
    for (unsigned i = 0; i < sizeof(name); ++i) addr.salg_name[i] = name[i];
    if (bind(alg.n, reinterpret_cast<const sockaddr*>(&addr), sizeof(addr)) != 0) return false;
    Fd op{accept4(alg.n, nullptr, nullptr, SOCK_CLOEXEC)};
    if (op.n < 0) return false;
    std::array<unsigned char, 64 * 1024> buf;
    off_t offset = 0;
    for (;;) {
        ssize_t n;
        do { n = pread(fd, buf.data(), buf.size(), offset); } while (n < 0 && errno == EINTR);
        if (n < 0 || n > before.st_size - offset) return false;
        if (!n) break;
        ssize_t sent = 0;
        while (sent < n) {
            ssize_t k;
            do { k = send(op.n, buf.data() + sent, static_cast<size_t>(n - sent), MSG_MORE | MSG_NOSIGNAL); }
            while (k < 0 && errno == EINTR);
            if (k <= 0) return false;
            sent += k;
        }
        offset += n;
    }
    if (offset != before.st_size || send(op.n, nullptr, 0, MSG_NOSIGNAL) != 0) return false;
    Digest value{};
    ssize_t n;
    do { n = recv(op.n, value.data(), value.size(), 0); } while (n < 0 && errno == EINTR);
    if (n != static_cast<ssize_t>(value.size()) || fstat(fd, &after) != 0 ||
        before.st_size != after.st_size || before.st_mtim.tv_sec != after.st_mtim.tv_sec ||
        before.st_mtim.tv_nsec != after.st_mtim.tv_nsec || before.st_ctim.tv_sec != after.st_ctim.tv_sec ||
        before.st_ctim.tv_nsec != after.st_ctim.tv_nsec) return false;
    digest = value;
    return true;
#else
    (void)fd; (void)digest;
    return false;
#endif
}
} // namespace KartCompilerHash
