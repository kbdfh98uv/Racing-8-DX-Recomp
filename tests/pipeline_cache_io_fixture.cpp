// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <memory>
#include <sstream>
#include <string>

constexpr int VK_SUCCESS = 0;
struct MockVulkan {
    size_t requested = 4;
    size_t reported = 4;
    int query_status = VK_SUCCESS;
    int read_status = VK_SUCCESS;
    int reads = 0;

    int vkGetPipelineCacheData(int, int, size_t* size, void* data) {
        if (!data) {
            *size = requested;
            return query_status;
        }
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
    std::ifstream file(Backend::PipelineCachePath(), std::ios::binary);
    auto saved = Backend::ReadPipelineCacheBlob(file);
    assert(saved.size == 4 && std::memcmp(saved.data.get(), "abcd", 4) == 0);
}
