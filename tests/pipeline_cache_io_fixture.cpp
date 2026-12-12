// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <atomic>
#include <cstdint>
#include <semaphore>
#include <system_error>
#include <thread>
#include <algorithm>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <sstream>
#include <string>

#ifdef __linux__
#include <csignal>
#include <sys/resource.h>
#endif

using u64 = std::uint64_t;
constexpr int VK_SUCCESS = 0;
struct MockVulkan {
    size_t requested = 4;
    size_t reported = 4;
    int query_status = VK_SUCCESS;
    int read_status = VK_SUCCESS;
    int reads = 0;
    bool hold = false;
    std::binary_semaphore unblock{0};

    int vkGetPipelineCacheData(int, int, size_t* size, void* data) {
        if (!data) {
            *size = requested;
            return query_status;
        }
        if (hold) unblock.acquire();
        ++reads;
        if (read_status == VK_SUCCESS && reported <= *size && reported > 0) {
            assert(reported <= 4);
            std::memcpy(data, "abcd", reported);
        }
        *size = reported;
        return read_status;
    }
};

struct Backend {
    static inline std::filesystem::path cache_path;
    static const auto& PipelineCachePath() { return cache_path; }
    int device = 1;
    int pipeline_cache = 1;
    MockVulkan vk;
    std::thread cache_save_thread;
    std::atomic<bool> cache_saving{false};
    size_t pipelines_saved = 0;
/* PATCHED_CACHE_IO */
};

class ReportedLengthStream : public std::stringbuf {
public:
    explicit ReportedLengthStream(std::streamoff length_) : std::stringbuf("a"), length(length_) {}
protected:
    pos_type seekoff(off_type offset, std::ios_base::seekdir way, std::ios_base::openmode mode) override {
        if (offset == 0 && (way == std::ios_base::end || way == std::ios_base::cur)) {
            return pos_type(length);
        }
        return std::stringbuf::seekoff(offset, way, mode);
    }
private:
    std::streamoff length;
};

int main(int argc, char** argv) {
    assert(argc == 2);
    const std::string payload{"\0\x7f\xff!", 4};
    std::istringstream stream(payload), empty("");
    auto blob = Backend::ReadPipelineCacheBlob(stream);
    assert(blob.size == payload.size() && std::memcmp(blob.data.get(), payload.data(), blob.size) == 0);
    assert(!Backend::ReadPipelineCacheBlob(empty).data);
    const std::string large(9000, 'q');
    for(size_t offset:{size_t{0},size_t{4096},size_t{8999}}){
        auto different=large;
        different[offset]='x';
        std::istringstream same(large), mismatch(different);
        assert(Backend::PipelineCacheMatches(same, large.data(), large.size()));
        assert(!Backend::PipelineCacheMatches(mismatch, large.data(), large.size()));
    }
    std::istringstream short_blob("abc"), long_blob("abcde"), null_blob("abcd");
    assert(!Backend::PipelineCacheMatches(short_blob, "abcd", 4));
    assert(!Backend::PipelineCacheMatches(long_blob, "abcd", 4));
    assert(!Backend::PipelineCacheMatches(null_blob, nullptr, 4));
    for (auto length : {std::streamoff{4}, std::streamoff{Backend::MaxPipelineCacheBytes + 1}}) {
        ReportedLengthStream fake(length);
        std::istream input(&fake);
        const auto result = Backend::ReadPipelineCacheBlob(input);
        assert(result.size == 0 && !result.data);
    }

    Backend::cache_path = std::filesystem::path(argv[1]) / "cache.bin";
    Backend b;
    b.WritePipelineCache();
    {
        std::ifstream file(Backend::PipelineCachePath(), std::ios::binary);
        auto saved = Backend::ReadPipelineCacheBlob(file);
        assert(saved.size == 4 && std::memcmp(saved.data.get(), "abcd", 4) == 0);
    }
#ifdef __linux__
    {
        // A tiny stream write may succeed in memory but fail when close flushes it.
        // Restrict only this fixture process and restore the limit immediately.
        rlimit saved_limit{};
        assert(getrlimit(RLIMIT_FSIZE, &saved_limit) == 0);
        const rlimit short_limit{1, saved_limit.rlim_max};
        const auto previous_handler = std::signal(SIGXFSZ, SIG_IGN);
        assert(previous_handler != SIG_ERR);
        assert(setrlimit(RLIMIT_FSIZE, &short_limit) == 0);
        b.vk.reported = 3; // Different payload forces a buffered temporary write.
        b.WritePipelineCache();
        assert(setrlimit(RLIMIT_FSIZE, &saved_limit) == 0);
        assert(std::signal(SIGXFSZ, previous_handler) != SIG_ERR);
        const auto temp = Backend::cache_path.string() + ".tmp";
        assert(!std::filesystem::exists(temp));
        {
            std::ifstream file(Backend::cache_path, std::ios::binary);
            auto saved = Backend::ReadPipelineCacheBlob(file);
            assert(saved.size == 4 && std::memcmp(saved.data.get(), "abcd", 4) == 0);
        }
        b.WritePipelineCache();
        {
            std::ifstream file(Backend::cache_path, std::ios::binary);
            auto saved = Backend::ReadPipelineCacheBlob(file);
            assert(saved.size == 3 && std::memcmp(saved.data.get(), "abc", 3) == 0);
        }
        b.vk.reported = 4;
        b.WritePipelineCache();
    }
#endif
    const auto old_time=std::filesystem::file_time_type::clock::now()-std::chrono::hours(24);
    std::filesystem::last_write_time(Backend::cache_path, old_time);
    const auto recorded_time=std::filesystem::last_write_time(Backend::cache_path);
    b.WritePipelineCache();
    assert(std::filesystem::last_write_time(Backend::cache_path)==recorded_time);
    b.vk.reads=1; // Retain existing counter expectations for the error cases.
    b.vk.requested = Backend::MaxPipelineCacheBytes + 1;
    b.WritePipelineCache();
    b.vk.requested = 0;
    b.WritePipelineCache();
    b.vk.requested = 4;
    b.vk.query_status = 1;
    b.WritePipelineCache();
    assert(b.vk.reads == 1);
    b.vk.query_status = VK_SUCCESS;
    b.vk.read_status = 1; // Includes VK_INCOMPLETE.
    b.WritePipelineCache();
    b.vk.read_status = VK_SUCCESS;
    for (size_t bad_size : {0u, 5u}) {
        b.vk.reported = bad_size;
        b.WritePipelineCache();
    }
    assert(b.vk.reads == 4);
    {
        Backend scheduled;
        scheduled.pipeline_cache = 0;
        scheduled.MaybeSavePipelineCache(900, 10);
        assert(!scheduled.cache_saving && scheduled.pipelines_saved == 0);
        scheduled.pipeline_cache = 1;
        scheduled.MaybeSavePipelineCache(899, 10);
        assert(!scheduled.cache_saving && scheduled.pipelines_saved == 0);
        scheduled.vk.hold = true;
        scheduled.MaybeSavePipelineCache(900, 10);
        assert(scheduled.cache_saving && scheduled.pipelines_saved == 10);
        scheduled.MaybeSavePipelineCache(2700, 20);
        assert(scheduled.cache_saving && scheduled.pipelines_saved == 10);
        scheduled.vk.unblock.release();
        scheduled.cache_save_thread.join();
        assert(!scheduled.cache_saving && scheduled.vk.reads == 1);
        scheduled.vk.hold = false;
        scheduled.MaybeSavePipelineCache(4500, 20);
        assert(scheduled.pipelines_saved == 20);
        scheduled.cache_save_thread.join();
        scheduled.MaybeSavePipelineCache(6300, 20);
        assert(!scheduled.cache_save_thread.joinable() && scheduled.vk.reads == 2);
    }
    std::ifstream file(Backend::PipelineCachePath(), std::ios::binary);
    auto saved = Backend::ReadPipelineCacheBlob(file);
    assert(saved.size == 4 && std::memcmp(saved.data.get(), "abcd", 4) == 0);
}
