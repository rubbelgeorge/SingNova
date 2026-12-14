// SPDX-License-Identifier: GPL-2.0-or-later

#include "song_folders.h"
#include "preview_wait.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstring>
#include <ctime>
#include <fstream>
#include <map>
#include <mutex>
#include <optional>
#include <regex>
#include <set>
#include <string_view>

#ifdef _WIN32
#include <windows.h>
#else
#include <clocale>
#include <cwctype>
#include <locale.h>
#include <wctype.h>
#if defined(__APPLE__)
#include <xlocale.h>
#endif
#endif
#include <fmt/format.h>
#include <nlohmann/json.hpp>
#include <openssl/md5.h>
#include <zlib.h>

#include "common/io_file.h"
#include "common/logging/log.h"
#include "common/path_util.h"
#include "common/types.h"
#include "core/file_sys/backends/host_fs.h"
#include "core/file_sys/ifile.h"

namespace SingStarHost {

namespace {

namespace fs = std::filesystem;
using Core::FileSys::FileMapContext;
using Core::FileSys::FileStat;
using Core::FileSys::IBackend;
using Core::FileSys::IDirectory;
using Core::FileSys::IFile;
using Common::FS::FileAccessMode;
using Common::FS::SeekOrigin;

// Same layout as the shipped packs and port/tools/psarc.py: PSARC 1.4, zlib, 64 KiB blocks,
// case-insensitive paths, text compressed, media stored raw.
constexpr u32 BlockSize = 0x10000;
constexpr u32 EntrySize = 30;
constexpr u32 HeaderSize = 32;
constexpr std::string_view Export = "FileSystem/Export/";
// Files of a song folder that go into FileSystem/Export/<id>/, as songpack.py writes them.
constexpr std::array<std::string_view, 4> MediaFiles{"video.mp4", "preview.mp4", "audiopreview.mp4",
                                                     "image.jpg"};
constexpr std::string_view Melody = "melody_1.xml";
// The shelf also asks for each cover page as a loose file below the pack's mount point.
constexpr std::string_view LooseCovers = "Data/FileSystem/Export/FileSystem/Export/textures/";

constexpr std::string_view ConfigTemplate =
    "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n"
    "<CONFIG xmlns:xsd=\"http://www.w3.org/2001/XMLSchema\" "
    "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" xmlns=\"http://www.singstargame.com\">\r\n"
    "  <VERSION version=\"1\">\r\n"
    "    <SONGS TIMESTAMP=\"2000-01-01T00:00:00\">\r\n"
    "      <PACK_NAME />\r\n"
    "      <LAYER>0</LAYER>\r\n"
    "      <SONG_LIST>FileSystem/Export/songs_1_0.xml</SONG_LIST>\r\n"
    "      <ACT_LIST>FileSystem/Export/acts_1_0.xml</ACT_LIST>\r\n"
    "      <PATH>FileSystem/Export/</PATH>\r\n"
    "    </SONGS>\r\n"
    "    <MELODY_CACHE>\r\n"
    "      <FILE>FileSystem/Export/melodies_1.chc</FILE>\r\n"
    "    </MELODY_CACHE>\r\n"
    "    <SONG_LISTS>\r\n"
    "      <FILE>FileSystem/Export/songlists_1.xml</FILE>\r\n"
    "    </SONG_LISTS>\r\n"
    "    <COVERS>\r\n"
    "      <LIST>FileSystem/Export/covers.xml</LIST>\r\n"
    "      <PATH>FileSystem/Export/textures/</PATH>\r\n"
    "    </COVERS>\r\n"
    "    <GAME_CREDITS>\r\n"
    "      <FILE>FileSystem/Export/credits.xml</FILE>\r\n"
    "    </GAME_CREDITS>\r\n"
    "  </VERSION>\r\n"
    "  <CROSS_TITLE_PRODUCT_CODE>00011</CROSS_TITLE_PRODUCT_CODE>\r\n"
    "  <PRODUCT_DESC>SingStar\xe2\x84\xa2 2014</PRODUCT_DESC>\r\n"
    "  <BRAND_NAME>SingStar</BRAND_NAME>\r\n"
    "  <PRODUCT_NAME>SingStar2014Int</PRODUCT_NAME>\r\n"
    "  <PRODUCT_CODE>00501</PRODUCT_CODE>\r\n"
    "  <TERRITORY>Europe</TERRITORY>\r\n"
    "  <SKU>International</SKU>\r\n"
    "  <DEFAULT_LANG>EN</DEFAULT_LANG>\r\n"
    "</CONFIG>";

// SingStar Celebration CUSA08824: the original Pack0 config.xml (no PACK_NAME, its own product).
constexpr std::string_view CelebrationConfigTemplate =
    "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n"
    "<CONFIG xmlns:xsd=\"http://www.w3.org/2001/XMLSchema\" "
    "xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" xmlns=\"http://www.singstargame.com\">\r\n"
    "  <VERSION version=\"1\">\r\n"
    "    <SONGS TIMESTAMP=\"2000-01-01T00:00:00Z\">\r\n"
    "      <LAYER>0</LAYER>\r\n"
    "      <SONG_LIST>FileSystem/Export/songs_1_0.xml</SONG_LIST>\r\n"
    "      <ACT_LIST>FileSystem/Export/acts_1_0.xml</ACT_LIST>\r\n"
    "      <PATH>FileSystem/Export/</PATH>\r\n"
    "    </SONGS>\r\n"
    "    <MELODY_CACHE>\r\n"
    "      <FILE>FileSystem/Export/melodies_1.chc</FILE>\r\n"
    "    </MELODY_CACHE>\r\n"
    "    <SONG_LISTS>\r\n"
    "      <FILE>FileSystem/Export/songlists_1.xml</FILE>\r\n"
    "    </SONG_LISTS>\r\n"
    "    <COVERS>\r\n"
    "      <LIST>FileSystem/Export/covers.xml</LIST>\r\n"
    "      <PATH>FileSystem/Export/textures/</PATH>\r\n"
    "    </COVERS>\r\n"
    "    <GAME_CREDITS>\r\n"
    "      <FILE>FileSystem/Export/credits.xml</FILE>\r\n"
    "    </GAME_CREDITS>\r\n"
    "  </VERSION>\r\n"
    "  <CROSS_TITLE_PRODUCT_CODE>00033</CROSS_TITLE_PRODUCT_CODE>\r\n"
    "  <BRAND_NAME>SingStar</BRAND_NAME>\r\n"
    "  <PRODUCT_NAME>SingStar Celeb</PRODUCT_NAME>\r\n"
    "  <PRODUCT_CODE>08824</PRODUCT_CODE>\r\n"
    "  <TERRITORY>Europe</TERRITORY>\r\n"
    "  <SKU>International</SKU>\r\n"
    "  <DEFAULT_LANG>EN</DEFAULT_LANG>\r\n"
    "</CONFIG>";

constexpr std::string_view CelebrationCreditsTemplate =
    "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n"
    "<GAME_CREDITS xmlns=\"http://www.singstargame.com\">\r\n"
    "  <CREDITS LANG=\"EN\">&lt;p&gt;SingStar Celebration&lt;/p&gt;</CREDITS>\r\n"
    "</GAME_CREDITS>\r\n";

constexpr std::string_view SonglistsTemplate =
    "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n"
    "<SUBSETS xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\" "
    "xmlns:xsd=\"http://www.w3.org/2001/XMLSchema\" xmlns=\"http://www.singstargame.com\">\r\n"
    "  <GROUP Name=\"Root\" />\r\n"
    "</SUBSETS>";

constexpr std::string_view CreditsTemplate =
    "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n"
    "<GAME_CREDITS xmlns=\"http://www.singstargame.com\">\r\n"
    "  <CREDITS LANG=\"EN\">&lt;p&gt;SingStar Ultimate Party&lt;/p&gt;</CREDITS>\r\n"
    "</GAME_CREDITS>\r\n";

std::string EmptyCatalog(std::string_view root) {
    return fmt::format("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\r\n"
                       "<{0} xmlns=\"http://www.singstargame.com\">\r\n</{0}>\r\n",
                       root);
}

// ---------------------------------------------------------------- text helpers

// Case mapping and letter tests follow Python's str.upper(), str.lower() and str.isalnum() in
// port/tools/songpack.py closely enough for song titles: Windows uses the system's Unicode tables,
// other platforms the C library's UTF-8 locale.
#ifdef _WIN32
std::wstring Wide(std::string_view text) {
    if (text.empty()) {
        return {};
    }
    const int length =
        MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    std::wstring out(static_cast<size_t>(length), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), length);
    return out;
}

std::string Utf8(std::wstring_view text) {
    if (text.empty()) {
        return {};
    }
    const int length = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                                           nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<size_t>(length), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), length,
                        nullptr, nullptr);
    return out;
}

void UpperInPlace(std::wstring& text) {
    CharUpperBuffW(text.data(), static_cast<DWORD>(text.size()));
}

void LowerInPlace(std::wstring& text) {
    CharLowerBuffW(text.data(), static_cast<DWORD>(text.size()));
}

bool IsAlnum(wchar_t c) {
    return IsCharAlphaNumericW(c) != FALSE;
}
#else
// wchar_t holds whole code points here (UTF-32). Invalid UTF-8 becomes U+FFFD, as in Python's
// errors="replace".
std::wstring Wide(std::string_view text) {
    std::wstring out;
    out.reserve(text.size());
    for (size_t i = 0; i < text.size();) {
        const auto lead = static_cast<unsigned char>(text[i]);
        size_t extra = 0;
        char32_t code = lead;
        if (lead >= 0x80) {
            extra = (lead & 0xE0) == 0xC0 ? 1 : (lead & 0xF0) == 0xE0 ? 2 : (lead & 0xF8) == 0xF0 ? 3 : 0;
            bool valid = extra != 0 && i + extra < text.size();
            for (size_t k = 1; valid && k <= extra; ++k) {
                valid = (static_cast<unsigned char>(text[i + k]) & 0xC0) == 0x80;
            }
            if (!valid) {
                out += static_cast<wchar_t>(0xFFFD);
                ++i;
                continue;
            }
            code = lead & (0x3F >> extra);
            for (size_t k = 1; k <= extra; ++k) {
                code = (code << 6) | (static_cast<unsigned char>(text[i + k]) & 0x3F);
            }
        }
        out += static_cast<wchar_t>(code);
        i += extra + 1;
    }
    return out;
}

std::string Utf8(std::wstring_view text) {
    std::string out;
    out.reserve(text.size());
    for (const wchar_t wc : text) {
        const auto c = static_cast<char32_t>(wc);
        if (c < 0x80) {
            out += static_cast<char>(c);
        } else if (c < 0x800) {
            out += static_cast<char>(0xC0 | (c >> 6));
            out += static_cast<char>(0x80 | (c & 0x3F));
        } else if (c < 0x10000) {
            out += static_cast<char>(0xE0 | (c >> 12));
            out += static_cast<char>(0x80 | ((c >> 6) & 0x3F));
            out += static_cast<char>(0x80 | (c & 0x3F));
        } else {
            out += static_cast<char>(0xF0 | (c >> 18));
            out += static_cast<char>(0x80 | ((c >> 12) & 0x3F));
            out += static_cast<char>(0x80 | ((c >> 6) & 0x3F));
            out += static_cast<char>(0x80 | (c & 0x3F));
        }
    }
    return out;
}

locale_t TextLocale() {
    static const locale_t locale = [] {
        for (const char* name : {"en_US.UTF-8", "C.UTF-8", "UTF-8"}) {
            if (const auto loc = newlocale(LC_CTYPE_MASK, name, static_cast<locale_t>(0))) {
                return loc;
            }
        }
        return static_cast<locale_t>(0);
    }();
    return locale;
}

void UpperInPlace(std::wstring& text) {
    const auto loc = TextLocale();
    for (auto& c : text) {
        c = loc ? towupper_l(c, loc) : std::towupper(c);
    }
}

void LowerInPlace(std::wstring& text) {
    const auto loc = TextLocale();
    for (auto& c : text) {
        c = loc ? towlower_l(c, loc) : std::towlower(c);
    }
}

bool IsAlnum(wchar_t c) {
    const auto loc = TextLocale();
    return loc ? iswalnum_l(c, loc) != 0 : std::iswalnum(c) != 0;
}
#endif

std::string Upper(std::string_view text) {
    auto wide = Wide(text);
    UpperInPlace(wide);
    return Utf8(wide);
}

std::string Lower(std::string_view text) {
    auto wide = Wide(text);
    LowerInPlace(wide);
    return Utf8(wide);
}

std::string AsciiUpper(std::string_view text) {
    std::string out(text);
    std::ranges::transform(out, out.begin(), [](unsigned char c) {
        return static_cast<char>(c >= 'a' && c <= 'z' ? c - 32 : c);
    });
    return out;
}

bool SameName(std::string_view a, std::string_view b) {
    return a.size() == b.size() && AsciiUpper(a) == AsciiUpper(b);
}

// xml.sax.saxutils.escape
std::string Escape(std::string_view text) {
    std::string out;
    out.reserve(text.size());
    for (const char c : text) {
        switch (c) {
        case '&':
            out += "&amp;";
            break;
        case '<':
            out += "&lt;";
            break;
        case '>':
            out += "&gt;";
            break;
        default:
            out += c;
        }
    }
    return out;
}

// songpack.key_of: upper case without punctuation, leading articles removed one after another.
// The original catalogs keep only letters, digits and spaces ("Ex's & Oh's" -> "EXS  OHS").
// Celebration matches the song previews by these keys: an apostrophe in a key put the preview of
// "I’m Like A Bird" on the neighbouring song.
std::string KeyOf(std::string_view text) {
    auto wide = Wide(text);
    UpperInPlace(wide);
    std::erase_if(wide, [](wchar_t c) { return c != L' ' && !IsAlnum(c); });
    auto key = Utf8(wide);
    for (const std::string_view article : {"THE ", "A ", "AN "}) {
        if (key.starts_with(article)) {
            key.erase(0, article.size());
        }
    }
    return key;
}

// songpack.phonemes: the letters and digits of the lower-case text, separated by spaces.
std::string Phonemes(std::string_view text) {
    auto wide = Wide(text);
    LowerInPlace(wide);
    std::wstring out;
    for (const wchar_t c : wide) {
        if (IsAlnum(c)) {
            if (!out.empty()) {
                out += L' ';
            }
            out += c;
        }
    }
    return out.empty() ? "x" : Utf8(out);
}

std::string InsertBefore(const std::string& document, std::string_view closing_tag,
                         const std::string& snippet) {
    const auto index = document.rfind(closing_tag);
    if (index == std::string::npos) {
        throw std::runtime_error(fmt::format("catalog without {}", closing_tag));
    }
    return document.substr(0, index) + snippet + "\r\n" + document.substr(index);
}

std::string ToString(const std::vector<u8>& data) {
    return {reinterpret_cast<const char*>(data.data()), data.size()};
}

std::vector<u8> ToBytes(std::string_view text) {
    return {text.begin(), text.end()};
}

u32 ReadBe32(const u8* p) {
    return (u32{p[0]} << 24) | (u32{p[1]} << 16) | (u32{p[2]} << 8) | u32{p[3]};
}

u64 ReadBe40(const u8* p) {
    u64 value = 0;
    for (int i = 0; i < 5; ++i) {
        value = (value << 8) | p[i];
    }
    return value;
}

void PutBe(std::vector<u8>& out, u64 value, int bytes) {
    for (int i = bytes - 1; i >= 0; --i) {
        out.push_back(static_cast<u8>(value >> (8 * i)));
    }
}

void PutLe32(std::vector<u8>& out, u32 value) {
    for (int i = 0; i < 4; ++i) {
        out.push_back(static_cast<u8>(value >> (8 * i)));
    }
}

u32 ReadLe32(const std::vector<u8>& data, size_t offset) {
    if (offset + 4 > data.size()) {
        throw std::runtime_error("melody cache is truncated");
    }
    return u32{data[offset]} | (u32{data[offset + 1]} << 8) | (u32{data[offset + 2]} << 16) |
           (u32{data[offset + 3]} << 24);
}

std::vector<u8> ReadHostFile(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error(fmt::format("cannot read {}", path.filename().string()));
    }
    return {std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
}

// ---------------------------------------------------------------- reading a real pack

struct PackEntry {
    u32 block;
    u64 length;
    u64 offset;
};

class PackReader {
public:
    explicit PackReader(std::unique_ptr<IFile> file) : m_file(std::move(file)) {
        std::array<u8, HeaderSize> header{};
        ReadAt(0, header.data(), header.size());
        if (std::memcmp(header.data(), "PSAR", 4) != 0 || std::memcmp(header.data() + 8, "zlib", 4)) {
            throw std::runtime_error("not a zlib PSARC archive");
        }
        const u32 toc_length = ReadBe32(&header[12]);
        const u32 entry_size = ReadBe32(&header[16]);
        const u32 entry_count = ReadBe32(&header[20]);
        m_block_size = ReadBe32(&header[24]);
        if (toc_length < HeaderSize || entry_size < EntrySize || entry_count == 0 ||
            m_block_size == 0 || u64{entry_count} * entry_size > toc_length - HeaderSize) {
            throw std::runtime_error("damaged PSARC table of contents");
        }
        std::vector<u8> toc(toc_length - HeaderSize);
        ReadAt(HeaderSize, toc.data(), toc.size());
        for (u32 i = 0; i < entry_count; ++i) {
            const u8* raw = toc.data() + u64{i} * entry_size;
            m_entries.push_back({ReadBe32(raw + 16), ReadBe40(raw + 20), ReadBe40(raw + 25)});
        }
        const int width = m_block_size <= 0x10000 ? 2 : m_block_size <= 0x1000000 ? 3 : 4;
        for (size_t at = u64{entry_count} * entry_size; at + width <= toc.size(); at += width) {
            u32 size = 0;
            for (int i = 0; i < width; ++i) {
                size = (size << 8) | toc[at + i];
            }
            m_block_sizes.push_back(size);
        }

        const auto manifest = ToString(Read(m_entries[0]));
        size_t index = 1;
        size_t start = 0;
        while (start < manifest.size() && index < m_entries.size()) {
            auto end = manifest.find('\n', start);
            if (end == std::string::npos) {
                end = manifest.size();
            }
            auto name = manifest.substr(start, end - start);
            if (!name.empty() && name.back() == '\r') {
                name.pop_back();
            }
            if (!name.empty()) {
                m_names.emplace(AsciiUpper(name), index++);
            }
            start = end + 1;
        }
    }

    std::optional<std::vector<u8>> Read(std::string_view name) {
        const auto it = m_names.find(AsciiUpper(name));
        if (it == m_names.end()) {
            return std::nullopt;
        }
        return Read(m_entries[it->second]);
    }

private:
    void ReadAt(u64 offset, void* dst, u64 size) {
        if (!m_file->Seek(static_cast<s64>(offset), SeekOrigin::SetOrigin) ||
            m_file->Read(dst, size) != static_cast<s64>(size)) {
            throw std::runtime_error("PSARC archive is truncated");
        }
    }

    std::vector<u8> Read(const PackEntry& entry) {
        std::vector<u8> out;
        out.reserve(entry.length);
        u64 remaining = entry.length;
        u64 offset = entry.offset;
        u32 block = entry.block;
        std::vector<u8> stored_data;
        while (remaining > 0) {
            if (block >= m_block_sizes.size()) {
                throw std::runtime_error("PSARC block table is too short");
            }
            const u64 stored = m_block_sizes[block] ? m_block_sizes[block] : m_block_size;
            const u64 expected = std::min<u64>(m_block_size, remaining);
            stored_data.resize(stored);
            ReadAt(offset, stored_data.data(), stored);
            const auto at = out.size();
            out.resize(at + expected);
            uLongf length = static_cast<uLongf>(expected);
            if (stored == expected) {
                std::memcpy(out.data() + at, stored_data.data(), expected);
            } else if (uncompress(out.data() + at, &length, stored_data.data(),
                                  static_cast<uLong>(stored)) != Z_OK ||
                       length != expected) {
                throw std::runtime_error("PSARC block does not decompress");
            }
            remaining -= expected;
            offset += stored;
            ++block;
        }
        return out;
    }

    std::unique_ptr<IFile> m_file;
    u32 m_block_size{};
    std::vector<PackEntry> m_entries;
    std::vector<u32> m_block_sizes;
    std::map<std::string, size_t> m_names;
};

// ---------------------------------------------------------------- the virtual pack

struct Segment {
    u64 start;
    u64 length;
    // Index into VirtualPack::paths, or npos for a range of VirtualPack::memory.
    size_t path;
    u64 source_offset;
};

struct VirtualPack {
    std::string name;
    u64 size{};
    std::vector<u8> memory;
    std::vector<Segment> segments;
    std::vector<fs::path> paths;
    std::time_t mtime{};
    u32 inode{};
    // Loose cover pages: upper-case path below /app0 -> cover file of the song folder.
    std::map<std::string, fs::path> covers;
};

struct Source {
    std::string name;
    std::vector<u8> data; // memory source, compressed in blocks
    fs::path path;        // host file, stored raw
    u64 length{};
};

std::vector<std::vector<u8>> CompressBlocks(const std::vector<u8>& data) {
    std::vector<std::vector<u8>> blocks;
    for (size_t at = 0; at < data.size(); at += BlockSize) {
        const auto length = std::min<size_t>(BlockSize, data.size() - at);
        std::vector<u8> packed(compressBound(static_cast<uLong>(length)));
        uLongf packed_length = static_cast<uLongf>(packed.size());
        if (compress2(packed.data(), &packed_length, data.data() + at, static_cast<uLong>(length),
                      9) == Z_OK &&
            packed_length < length) {
            packed.resize(packed_length);
            blocks.push_back(std::move(packed));
        } else {
            blocks.emplace_back(data.begin() + at, data.begin() + at + length);
        }
    }
    return blocks;
}

std::shared_ptr<VirtualPack> WritePack(std::string name, std::vector<Source> sources,
                                       std::time_t mtime) {
    std::vector<u8> manifest;
    for (size_t i = 0; i < sources.size(); ++i) {
        if (i) {
            manifest.push_back('\n');
        }
        manifest.insert(manifest.end(), sources[i].name.begin(), sources[i].name.end());
    }
    sources.insert(sources.begin(), Source{.name = "/manifest", .data = std::move(manifest)});

    struct Plan {
        std::vector<std::vector<u8>> blocks; // memory sources
        std::vector<u32> sizes;              // stored size per block, 0 for a full raw block
        u64 stored{};
    };
    std::vector<Plan> plans(sources.size());
    u64 block_count = 0;
    for (size_t i = 0; i < sources.size(); ++i) {
        auto& source = sources[i];
        auto& plan = plans[i];
        if (source.path.empty()) {
            source.length = source.data.size();
            plan.blocks = CompressBlocks(source.data);
            for (const auto& block : plan.blocks) {
                plan.sizes.push_back(block.size() == BlockSize ? 0 : static_cast<u32>(block.size()));
                plan.stored += block.size();
            }
        } else {
            for (u64 at = 0; at < source.length; at += BlockSize) {
                const u64 length = std::min<u64>(BlockSize, source.length - at);
                plan.sizes.push_back(length == BlockSize ? 0 : static_cast<u32>(length));
            }
            plan.stored = source.length;
        }
        block_count += plan.sizes.size();
    }

    auto pack = std::make_shared<VirtualPack>();
    pack->name = std::move(name);
    pack->mtime = mtime;
    const u64 toc_length = HeaderSize + u64{EntrySize} * sources.size() + 2 * block_count;
    if (toc_length > 0xFFFFFFFFull) {
        throw std::runtime_error("too many songs for one pack");
    }
    auto& head = pack->memory;
    head.insert(head.end(), {'P', 'S', 'A', 'R'});
    PutBe(head, 1, 2);
    PutBe(head, 4, 2);
    head.insert(head.end(), {'z', 'l', 'i', 'b'});
    PutBe(head, toc_length, 4);
    PutBe(head, EntrySize, 4);
    PutBe(head, sources.size(), 4);
    PutBe(head, BlockSize, 4);
    PutBe(head, 1, 4); // case-insensitive paths

    u64 block_index = 0;
    u64 offset = toc_length;
    for (size_t i = 0; i < sources.size(); ++i) {
        std::array<u8, MD5_DIGEST_LENGTH> md5{};
        if (i != 0) {
            const auto upper = AsciiUpper(sources[i].name);
            MD5(reinterpret_cast<const unsigned char*>(upper.data()), upper.size(), md5.data());
        }
        head.insert(head.end(), md5.begin(), md5.end());
        PutBe(head, block_index, 4);
        PutBe(head, sources[i].length, 5);
        PutBe(head, offset, 5);
        block_index += plans[i].sizes.size();
        offset += plans[i].stored;
    }
    for (const auto& plan : plans) {
        for (const u32 size : plan.sizes) {
            PutBe(head, size, 2);
        }
    }

    // Memory blocks go behind the table of contents in one buffer; host files are referenced.
    u64 position = toc_length;
    for (size_t i = 0; i < sources.size(); ++i) {
        if (sources[i].path.empty()) {
            const u64 at = head.size();
            for (const auto& block : plans[i].blocks) {
                head.insert(head.end(), block.begin(), block.end());
            }
            if (plans[i].stored) {
                pack->segments.push_back({position, plans[i].stored, std::string::npos, at});
            }
        } else if (plans[i].stored) {
            pack->paths.push_back(sources[i].path);
            pack->segments.push_back({position, plans[i].stored, pack->paths.size() - 1, 0});
        }
        position += plans[i].stored;
    }
    // The table of contents itself.
    pack->segments.insert(pack->segments.begin(), {0, toc_length, std::string::npos, 0});
    pack->size = position;
    return pack;
}

class VirtualPackFile final : public IFile {
public:
    explicit VirtualPackFile(std::shared_ptr<const VirtualPack> pack) : m_pack(std::move(pack)) {}

    s64 Read(void* dst, u64 size) override {
        std::scoped_lock lock{m_mutex};
        const u64 count = m_pos >= m_pack->size ? 0 : std::min(size, m_pack->size - m_pos);
        ReadAt(static_cast<u8*>(dst), m_pos, count);
        m_pos += count;
        return static_cast<s64>(count);
    }

    s64 Write(const void*, u64) override {
        return -1;
    }

    bool Seek(s64 offset, SeekOrigin origin) override {
        std::scoped_lock lock{m_mutex};
        s64 base = 0;
        if (origin == SeekOrigin::CurrentPosition) {
            base = static_cast<s64>(m_pos);
        } else if (origin == SeekOrigin::End) {
            base = static_cast<s64>(m_pack->size);
        }
        if (base + offset < 0) {
            return false;
        }
        m_pos = static_cast<u64>(base + offset);
        return true;
    }

    u64 Tell() const override {
        std::scoped_lock lock{m_mutex};
        return m_pos;
    }

    u64 Size() const override {
        return m_pack->size;
    }

    bool Flush() override {
        return true;
    }

    bool IsOpen() const override {
        return true;
    }

    void Stat(FileStat& out) override {
        out = {};
        out.size = m_pack->size;
        out.inode = m_pack->inode;
        out.mtime_sec = out.atime_sec = out.ctime_sec = m_pack->mtime;
    }

    bool Map(u8* addr, u64 size, u64 offset, u32 raw_prot, const FileMapContext& ctx) override {
        ctx.map_anonymous(addr, size);
        std::scoped_lock lock{m_mutex};
        const u64 count = offset >= m_pack->size ? 0 : std::min(size, m_pack->size - offset);
        ReadAt(addr, offset, count);
        std::memset(addr + count, 0, size - count);
        ctx.protect(addr, size, raw_prot);
        return true;
    }

private:
    void ReadAt(u8* dst, u64 offset, u64 size) {
        const auto& segments = m_pack->segments;
        auto it = std::upper_bound(segments.begin(), segments.end(), offset,
                                   [](u64 value, const Segment& s) { return value < s.start; });
        if (it != segments.begin()) {
            --it;
        }
        while (size > 0 && it != segments.end()) {
            const u64 inside = offset - it->start;
            const u64 count = std::min(size, it->length - inside);
            if (it->path == std::string::npos) {
                std::memcpy(dst, m_pack->memory.data() + it->source_offset + inside, count);
            } else {
                auto& file = Host(it->path);
                u64 got = 0;
                if (file.IsOpen() && file.Seek(static_cast<s64>(inside))) {
                    got = file.ReadRaw<u8>(dst, count);
                    if (got) {
                        const auto& path = m_pack->paths[it->path];
                        static const fs::path audio{"audiopreview.mp4"};
                        static const fs::path video{"video.mp4"};
                        static const fs::path preview{"preview.mp4"};
                        if (path.native().ends_with(audio.native())) {
                            PreviewWait::last_audio_read.store(PreviewWait::Clock::now());
                        } else if (path.native().ends_with(video.native()) ||
                                   path.native().ends_with(preview.native())) {
                            PreviewWait::last_audio_read.store({});
                        }
                    }
                }
                if (got < count) {
                    // The song file changed or vanished while the game runs.
                    std::memset(dst + got, 0, count - got);
                    LOG_WARNING(Loader, "Song folder file is shorter than expected: {}",
                                Common::FS::PathToUTF8String(m_pack->paths[it->path]));
                }
            }
            dst += count;
            offset += count;
            size -= count;
            ++it;
        }
    }

    Common::FS::IOFile& Host(size_t path) {
        for (auto& [index, file] : m_files) {
            if (index == path && file) {
                return *file;
            }
        }
        auto& slot = m_files[m_next++ % m_files.size()];
        slot.first = path;
        slot.second =
            std::make_unique<Common::FS::IOFile>(m_pack->paths[path], FileAccessMode::Read);
        return *slot.second;
    }

    std::shared_ptr<const VirtualPack> m_pack;
    mutable std::mutex m_mutex;
    u64 m_pos{};
    std::array<std::pair<size_t, std::unique_ptr<Common::FS::IOFile>>, 4> m_files{};
    size_t m_next{};
};

// ---------------------------------------------------------------- catalog

struct FolderSong {
    u32 id{};
    fs::path folder;
    nlohmann::json info;
    std::vector<u8> melody;
    fs::path cover;
    int cover_size{};
};

std::string Number(const nlohmann::json& value, std::string_view format) {
    return fmt::format(fmt::runtime(format), value.get<double>());
}

std::string SongXml(const FolderSong& song, u32 act_id) {
    const auto& info = song.info;
    const auto title = info.at("title").get<std::string>();
    const auto artist = info.at("artist").get<std::string>();
    const auto length = Number(info.at("media_seconds"), "{:.1f}");
    const auto& preview_start = info.at("preview_start");
    const auto frames = info.at("frames").get<u64>();
    u32 width = 1280, height = 720;
    if (const auto size = info.find("video_size"); size != info.end()) {
        width = size->at(0).get<u32>();
        height = size->at(1).get<u32>();
    }
    std::string frame_rate = "25";
    if (const auto rate = info.find("frame_rate"); rate != info.end()) {
        frame_rate = rate->is_string() ? rate->get<std::string>() : rate->dump();
    }
    const auto& normal = info.at("medley_seconds").at("Normal");
    const auto& micro = info.at("medley_seconds").at("Micro");
    const std::vector<std::string> lines{
        fmt::format("  <SONG ID=\"{}\" PERFORMANCE_TYPE=\"MIXED_GROUP\">", song.id),
        fmt::format("    <TITLE>{}</TITLE>", Escape(title)),
        fmt::format("    <TITLE_KEY>{}</TITLE_KEY>", Escape(KeyOf(title))),
        "    <TITLE_PHONEMES>",
        "      <PHONEME_SET LANG=\"EN\">",
        fmt::format("        <PHONEME>{}</PHONEME>", Escape(Phonemes(title))),
        "      </PHONEME_SET>",
        "    </TITLE_PHONEMES>",
        "    <ALBUM />",
        "    <SHORT_VER>false</SHORT_VER>",
        "    <ORIG_GAMEVER>UltraStar import</ORIG_GAMEVER>",
        fmt::format("    <CREDITS>{} performed by {}</CREDITS>", Escape(title), Escape(artist)),
        fmt::format("    <TEMPO BPM=\"{}\" RESOLUTION=\"Demisemiquaver\" />",
                    Number(info.at("tempo"), "{:g}")),
        fmt::format("    <CHORUS TIME=\"{}\" />", Number(preview_start, "{:.4f}")),
        "    <INFO>",
        fmt::format("      <GENRE>{}</GENRE>", Escape(info.at("genre").get<std::string>())),
        "      <GAMEPLAY>Singing</GAMEPLAY>",
        fmt::format("      <RELEASE_DATE>{}-01-01</RELEASE_DATE>", info.at("year").get<std::string>()),
        fmt::format("      <VOXLANGUAGE>{}</VOXLANGUAGE>", info.at("language").get<std::string>()),
        "      <RATING_PEGI PCL=\"2\" />",
        "    </INFO>",
        "    <MEDLEYS>",
        fmt::format("      <TYPE Start=\"{}\" End=\"{}\">Normal</TYPE>", Number(normal.at(0), "{:.4f}"),
                    Number(normal.at(1), "{:.4f}")),
        fmt::format("      <TYPE Start=\"{}\" End=\"{}\">Micro</TYPE>", Number(micro.at(0), "{:.4f}"),
                    Number(micro.at(1), "{:.4f}")),
        "    </MEDLEYS>",
        fmt::format("    <PERFORMED_BY ID=\"{}\">", act_id),
        fmt::format("      <ACT ID=\"{}\" />", act_id),
        "    </PERFORMED_BY>",
        fmt::format("    <PERFORMANCE_NAME>{}</PERFORMANCE_NAME>", Escape(artist)),
        fmt::format("    <PERFORMANCE_NAME_KEY>{}</PERFORMANCE_NAME_KEY>", Escape(KeyOf(artist))),
        "    <PERFORMANCE_NAME_PHONEMES>",
        "      <PHONEME_SET LANG=\"EN\">",
        fmt::format("        <PHONEME>{}</PHONEME>", Escape(Phonemes(artist))),
        "      </PHONEME_SET>",
        "    </PERFORMANCE_NAME_PHONEMES>",
        "    <MUSIC REVISION=\"1.0\">",
        "      <TRACK ID=\"0\" NAME=\"Stereo\" />",
        "    </MUSIC>",
        "    <MELODY REVISION=\"1.0\" />",
        fmt::format("    <VIDEO REVISION=\"1.0\" FRAME_COUNT=\"{}\" WIDTH=\"{}\" HEIGHT=\"{}\" "
                    "FRAME_RATE=\"{}\" LENGTH=\"{}\" PREVIEWSTART=\"{}\">",
                    frames, width, height, frame_rate, length, Number(preview_start, "{:.2f}")),
        fmt::format("      <TRACK ID=\"0\" NAME=\"HDVideo\" FRAME_COUNT=\"{}\" WIDTH=\"{}\" "
                    "HEIGHT=\"{}\" FRAME_RATE=\"{}\" LENGTH=\"{}\" />",
                    frames, width, height, frame_rate, length),
        "    </VIDEO>",
        "    <PREV_VIDEO FOURCC=\"avc1\" />",
        "  </SONG>",
    };
    std::string out;
    for (size_t i = 0; i < lines.size(); ++i) {
        if (i) {
            out += "\r\n";
        }
        out += lines[i];
    }
    return out;
}

std::time_t LatestChange(std::time_t latest, const fs::path& path) {
    std::error_code ec;
    const auto time = fs::last_write_time(path, ec);
    if (ec) {
        return latest;
    }
#ifdef _WIN32
    const auto system = std::chrono::clock_cast<std::chrono::system_clock>(time);
#else
    // libc++ on macOS has no clock_cast for file_clock, but file_clock::to_sys.
    const auto system = std::chrono::time_point_cast<std::chrono::system_clock::duration>(
        std::chrono::file_clock::to_sys(time));
#endif
    return std::max(latest, std::chrono::system_clock::to_time_t(system));
}

std::optional<FolderSong> LoadSong(const fs::path& folder, std::string& problem,
                                   std::time_t& latest) {
    const auto json_path = folder / "song.json";
    std::error_code ec;
    if (!fs::is_regular_file(json_path, ec)) {
        problem = "no song.json";
        return std::nullopt;
    }
    FolderSong song;
    song.folder = folder;
    try {
        const auto text = ReadHostFile(json_path);
        song.info = nlohmann::json::parse(text.begin(), text.end());
        song.id = song.info.at("id").get<u32>();
        // Every field the catalog needs, so a damaged song.json fails here and not halfway.
        song.info.at("title").get<std::string>();
        song.info.at("artist").get<std::string>();
        song.info.at("year").get<std::string>();
        song.info.at("language").get<std::string>();
        song.info.at("genre").get<std::string>();
        song.info.at("tempo").get<double>();
        song.info.at("media_seconds").get<double>();
        song.info.at("preview_start").get<double>();
        song.info.at("frames").get<u64>();
        for (const auto* kind : {"Normal", "Micro"}) {
            const auto& window = song.info.at("medley_seconds").at(kind);
            window.at(0).get<double>();
            window.at(1).get<double>();
        }
        SongXml(song, song.id);
    } catch (const std::exception& error) {
        problem = fmt::format("song.json unreadable ({})", error.what());
        return std::nullopt;
    }
    for (const auto name : MediaFiles) {
        if (!fs::is_regular_file(folder / name, ec) || fs::file_size(folder / name, ec) == 0) {
            problem = fmt::format("{} missing", name);
            return std::nullopt;
        }
    }
    if (fs::is_regular_file(folder / "cover-512.jpg", ec)) {
        song.cover = folder / "cover-512.jpg";
        song.cover_size = 512;
    } else if (fs::is_regular_file(folder / "cover.jpg", ec)) {
        song.cover = folder / "cover.jpg";
        song.cover_size = 256;
    } else {
        problem = "no cover-512.jpg or cover.jpg";
        return std::nullopt;
    }
    try {
        song.melody = ReadHostFile(folder / Melody);
    } catch (const std::exception&) {
        problem = fmt::format("{} missing", Melody);
        return std::nullopt;
    }
    if (song.melody.empty()) {
        problem = fmt::format("{} is empty", Melody);
        return std::nullopt;
    }
    latest = LatestChange(latest, folder);
    latest = LatestChange(latest, json_path);
    latest = LatestChange(latest, folder / Melody);
    latest = LatestChange(latest, song.cover);
    for (const auto name : MediaFiles) {
        latest = LatestChange(latest, folder / name);
    }
    return song;
}

struct Catalog {
    std::string config, songs, acts, covers;
    std::vector<u8> melodies;
    std::optional<std::string> songlists, credits;
    std::set<u32> song_ids;
    u32 next_page{};
};

Catalog CatalogFromPack(PackReader& pack) {
    Catalog catalog;
    const auto read = [&](std::string_view name) {
        auto data = pack.Read(fmt::format("{}{}", Export, name));
        if (!data) {
            throw std::runtime_error(fmt::format("{} missing", name));
        }
        return std::move(*data);
    };
    catalog.config = ToString(read("config.xml"));
    catalog.songs = ToString(read("songs_1_0.xml"));
    catalog.acts = ToString(read("acts_1_0.xml"));
    catalog.covers = ToString(read("covers.xml"));
    catalog.melodies = read("melodies_1.chc");
    static const std::regex song_id{R"re(<SONG ID="(\d+)")re"};
    for (std::sregex_iterator it{catalog.songs.begin(), catalog.songs.end(), song_id}, end; it != end;
         ++it) {
        catalog.song_ids.insert(static_cast<u32>(std::stoul((*it)[1].str())));
    }
    static const std::regex page{R"re(TEXTURE="page_(\d+)")re"};
    for (std::sregex_iterator it{catalog.covers.begin(), catalog.covers.end(), page}, end; it != end;
         ++it) {
        catalog.next_page = std::max(catalog.next_page, static_cast<u32>(std::stoul((*it)[1].str())) + 1);
    }
    return catalog;
}

Catalog EmptyCatalogs(std::string_view title_id) {
    const bool celebration = title_id == "CUSA08824";
    Catalog catalog;
    catalog.config = celebration ? CelebrationConfigTemplate : ConfigTemplate;
    catalog.songs = EmptyCatalog("SONG_SET");
    catalog.acts = EmptyCatalog("ACT_SET");
    catalog.covers = EmptyCatalog("TPAGE_BIT_SET");
    catalog.songlists = std::string(SonglistsTemplate);
    catalog.credits = std::string(celebration ? CelebrationCreditsTemplate : CreditsTemplate);
    return catalog;
}

// melodies_1.chc: u32 count, count x (u32 id, u32 offset, u32 packed size, u32 xml size), zlib blobs.
std::vector<u8> MelodyCache(const std::vector<u8>& base, const std::vector<FolderSong>& songs) {
    struct Blob {
        u32 id, size;
        std::vector<u8> packed;
    };
    std::vector<Blob> blobs;
    if (!base.empty()) {
        const u32 count = ReadLe32(base, 0);
        for (u32 i = 0; i < count; ++i) {
            const u32 id = ReadLe32(base, 4 + 16 * i);
            const u32 offset = ReadLe32(base, 8 + 16 * i);
            const u32 packed = ReadLe32(base, 12 + 16 * i);
            const u32 size = ReadLe32(base, 16 + 16 * i);
            if (u64{offset} + packed > base.size()) {
                throw std::runtime_error("melody cache is truncated");
            }
            blobs.push_back({id, size, {base.begin() + offset, base.begin() + offset + packed}});
        }
    }
    for (const auto& song : songs) {
        std::vector<u8> packed(compressBound(static_cast<uLong>(song.melody.size())));
        uLongf length = static_cast<uLongf>(packed.size());
        if (compress2(packed.data(), &length, song.melody.data(),
                      static_cast<uLong>(song.melody.size()), 9) != Z_OK) {
            throw std::runtime_error("melody does not compress");
        }
        packed.resize(length);
        blobs.push_back({song.id, static_cast<u32>(song.melody.size()), std::move(packed)});
    }
    std::vector<u8> out;
    PutLe32(out, static_cast<u32>(blobs.size()));
    u32 offset = static_cast<u32>(4 + 16 * blobs.size());
    for (const auto& blob : blobs) {
        PutLe32(out, blob.id);
        PutLe32(out, offset);
        PutLe32(out, static_cast<u32>(blob.packed.size()));
        PutLe32(out, blob.size);
        offset += static_cast<u32>(blob.packed.size());
    }
    for (const auto& blob : blobs) {
        out.insert(out.end(), blob.packed.begin(), blob.packed.end());
    }
    return out;
}

std::string Timestamp(std::time_t time) {
    std::tm local{};
#ifdef _WIN32
    localtime_s(&local, &time);
#else
    localtime_r(&time, &local);
#endif
    std::array<char, 32> text{};
    std::strftime(text.data(), text.size(), "%Y-%m-%dT%H:%M:%S", &local);
    return text.data();
}

// ---------------------------------------------------------------- building

fs::path g_game;
fs::path g_songs;
std::string g_title_id;
std::once_flag g_once;
std::shared_ptr<VirtualPack> g_pack;
std::vector<std::string> g_report;
std::vector<std::shared_ptr<IBackend>> g_lower;
std::mutex g_lower_mutex;

std::unique_ptr<IFile> OpenLower(const std::string& name) {
    for (const auto& backend : g_lower) {
        if (backend->Exists(name) && !backend->IsDirectory(name)) {
            if (auto file = backend->Open(name, FileAccessMode::Read); file && file->IsOpen()) {
                return file;
            }
        }
    }
    return nullptr;
}

// Every folder below the song folder that holds a song.json is one song, whatever its name:
// songs/build/<id>/ from songpack.py as well as a named folder such as songs/Artist - Title/ that
// also keeps its UltraStar sources (.txt, .ogg, ...), which are ignored. Folders without a
// song.json (songs/build/, an UltraStar library, ...) are searched further down. Hidden folders
// (.name) are left out.
constexpr int MaxSongDepth = 4;

void CollectSongFolders(const fs::path& folder, int depth, std::vector<fs::path>& songs,
                        std::vector<fs::path>& without_songs) {
    std::error_code ec;
    std::vector<fs::path> children;
    for (fs::directory_iterator it{folder, ec}, end; !ec && it != end; it.increment(ec)) {
        std::error_code type_ec;
        const auto name = it->path().filename().native();
        if (it->is_directory(type_ec) && !name.empty() && name.front() != '.') {
            children.push_back(it->path());
        }
    }
    std::ranges::sort(children);
    for (const auto& child : children) {
        if (fs::is_regular_file(child / "song.json", ec)) {
            songs.push_back(child);
            continue;
        }
        const auto before = songs.size();
        if (depth + 1 < MaxSongDepth) {
            CollectSongFolders(child, depth + 1, songs, without_songs);
        }
        // Only worth a note directly in the song folder; deeper ones are source libraries.
        if (depth == 0 && songs.size() == before) {
            without_songs.push_back(child);
        }
    }
}

// Song folder relative to the configured one, in UTF-8 with forward slashes.
std::string FolderLabel(const fs::path& folder) {
    auto label = Common::FS::PathToUTF8String(folder.lexically_relative(g_songs));
    std::ranges::replace(label, '\\', '/');
    return label;
}

void Build() {
    std::vector<std::shared_ptr<IBackend>> lower;
    {
        std::scoped_lock lock{g_lower_mutex};
        lower = g_lower;
    }
    const auto exists = [&](const std::string& name) {
        return std::ranges::any_of(lower, [&](const auto& b) { return b->Exists(name); });
    };
    int last_pack = -1;
    while (last_pack < 63 && exists(fmt::format("Pack{}.psarc", last_pack + 1))) {
        ++last_pack;
    }
    const auto name = fmt::format("Pack{}.psarc", last_pack + 1);

    Catalog catalog = EmptyCatalogs(g_title_id);
    std::string base_name = "built-in empty catalog";
    if (last_pack >= 0) {
        base_name = fmt::format("Pack{}.psarc", last_pack);
        try {
            auto file = OpenLower(base_name);
            if (!file) {
                throw std::runtime_error("cannot be opened");
            }
            PackReader reader(std::move(file));
            catalog = CatalogFromPack(reader);
        } catch (const std::exception& error) {
            LOG_ERROR(Loader, "Song folders: catalog of {} unreadable ({}), folder songs left out",
                      base_name, error.what());
            g_report.push_back(fmt::format("error: catalog of {} unreadable ({})", base_name,
                                           error.what()));
            return;
        }
    }

    std::vector<FolderSong> songs;
    std::time_t latest = LatestChange(0, g_songs);
    std::error_code ec;
    std::vector<fs::path> folders, without_songs;
    CollectSongFolders(g_songs, 0, folders, without_songs);
    for (const auto& folder : without_songs) {
        LOG_INFO(Loader, "Song folder {} skipped: no song.json in it", FolderLabel(folder));
        g_report.push_back(fmt::format("skipped {}: no song.json in it", FolderLabel(folder)));
    }
    std::set<u32> taken = catalog.song_ids;
    for (const auto& folder : folders) {
        std::string problem;
        auto song = LoadSong(folder, problem, latest);
        const auto label = FolderLabel(folder);
        if (!song) {
            LOG_WARNING(Loader, "Song folder {} skipped: {}", label, problem);
            g_report.push_back(fmt::format("skipped {}: {}", label, problem));
            continue;
        }
        if (!taken.insert(song->id).second) {
            const auto where = catalog.song_ids.contains(song->id) ? base_name : "another folder";
            LOG_INFO(Loader, "Song folder {} skipped: id {} is already in {}", label, song->id, where);
            g_report.push_back(fmt::format("skipped {}: id {} is already in {}", label, song->id, where));
            continue;
        }
        songs.push_back(std::move(*song));
    }
    std::ranges::sort(songs, {}, &FolderSong::id);
    if (songs.empty()) {
        LOG_INFO(Loader, "Song folders: no new songs in {}", Common::FS::PathToUTF8String(g_songs));
        g_report.push_back("no new songs");
        return;
    }

    std::map<std::string, u32> acts;
    static const std::regex act{R"re(<ACT ID="(\d+)">\s*<NAME>([^<]*)</NAME>)re"};
    for (std::sregex_iterator it{catalog.acts.begin(), catalog.acts.end(), act}, end; it != end;
         ++it) {
        acts.emplace(Lower((*it)[2].str()), static_cast<u32>(std::stoul((*it)[1].str())));
    }

    std::vector<Source> sources;
    std::string song_snippets, act_snippets, cover_snippets;
    const auto append = [](std::string& snippets, const std::string& snippet) {
        if (!snippets.empty()) {
            snippets += "\r\n";
        }
        snippets += snippet;
    };
    std::vector<Source> files;
    std::map<std::string, fs::path> covers;
    u32 page = catalog.next_page;
    for (const auto& song : songs) {
        const auto artist = song.info.at("artist").get<std::string>();
        const auto key = Lower(Escape(artist));
        auto act_it = acts.find(key);
        if (act_it == acts.end()) {
            act_it = acts.emplace(key, song.id).first;
            append(act_snippets, fmt::format("  <ACT ID=\"{}\">\r\n    <NAME>{}</NAME>\r\n"
                                             "    <NAME_KEY>{}</NAME_KEY>\r\n  </ACT>",
                                             song.id, Escape(artist), Escape(KeyOf(artist))));
        }
        append(song_snippets, SongXml(song, act_it->second));
        append(cover_snippets,
               fmt::format("  <TPAGE_BIT NAME=\"cover_{}\" TEXTURE=\"page_{}\" U=\"0\" V=\"0\" "
                           "WIDTH=\"{}\" HEIGHT=\"{}\" />",
                           song.id, page, song.cover_size, song.cover_size));
        const auto folder = fmt::format("{}{}/", Export, song.id);
        files.push_back({.name = folder + std::string(Melody), .data = song.melody});
        for (const auto media : MediaFiles) {
            const auto path = song.folder / media;
            files.push_back({.name = folder + std::string(media),
                             .path = path,
                             .length = fs::file_size(path, ec)});
        }
        files.push_back({.name = fmt::format("{}textures/page_{}.jpg", Export, page),
                         .path = song.cover,
                         .length = fs::file_size(song.cover, ec)});
        covers.emplace(AsciiUpper(fmt::format("{}page_{}.jpg", LooseCovers, page)), song.cover);
        g_report.push_back(fmt::format("{} {} - {}", song.id, artist,
                                       song.info.at("title").get<std::string>()));
        ++page;
    }

    catalog.songs = InsertBefore(catalog.songs, "</SONG_SET>", song_snippets);
    catalog.covers = InsertBefore(catalog.covers, "</TPAGE_BIT_SET>", cover_snippets);
    if (!act_snippets.empty()) {
        catalog.acts = InsertBefore(catalog.acts, "</ACT_SET>", act_snippets);
    }
    static const std::regex timestamp{R"re(TIMESTAMP="[^"]*")re"};
    catalog.config = std::regex_replace(catalog.config, timestamp,
                                        fmt::format("TIMESTAMP=\"{}\"", Timestamp(latest)),
                                        std::regex_constants::format_first_only);

    sources.push_back({.name = fmt::format("{}acts_1_0.xml", Export), .data = ToBytes(catalog.acts)});
    sources.push_back({.name = fmt::format("{}config.xml", Export), .data = ToBytes(catalog.config)});
    sources.push_back({.name = fmt::format("{}covers.xml", Export), .data = ToBytes(catalog.covers)});
    sources.push_back({.name = fmt::format("{}melodies_1.chc", Export),
                       .data = MelodyCache(catalog.melodies, songs)});
    sources.push_back({.name = fmt::format("{}songs_1_0.xml", Export), .data = ToBytes(catalog.songs)});
    if (catalog.songlists) {
        sources.push_back({.name = fmt::format("{}songlists_1.xml", Export),
                           .data = ToBytes(*catalog.songlists)});
    }
    if (catalog.credits) {
        sources.push_back({.name = fmt::format("{}credits.xml", Export),
                           .data = ToBytes(*catalog.credits)});
    }
    for (auto& file : files) {
        sources.push_back(std::move(file));
    }

    auto pack = WritePack(name, std::move(sources), latest);
    pack->covers = std::move(covers);
    pack->inode = Core::FileSys::GetGuestInode(Core::FileSys::FileIdentity{
                      .kind = Core::FileSys::FileIdentity::Kind::ArchiveEntry,
                      .node = 0x53530000u + static_cast<u32>(last_pack + 1)})
                      .value_or(0);
    LOG_INFO(Loader, "Song folders: {} song(s) from {} served as /app0/{} ({:.1f} MB) on top of {}",
             songs.size(), Common::FS::PathToUTF8String(g_songs), name, pack->size / 1e6, base_name);
    g_pack = std::move(pack);
}

std::shared_ptr<VirtualPack> Pack() {
    std::call_once(g_once, [] {
        try {
            Build();
        } catch (const std::exception& error) {
            LOG_ERROR(Loader, "Song folders: virtual pack not built ({})", error.what());
            g_report.push_back(fmt::format("error: {}", error.what()));
            g_pack.reset();
        }
    });
    return g_pack;
}

class SongFolderFs final : public IBackend {
public:
    bool Exists(std::string_view rel_path) override {
        return MatchesPack(rel_path) || MatchesCover(rel_path);
    }

    bool IsDirectory(std::string_view) override {
        return false;
    }

    std::unique_ptr<IFile> Open(std::string_view rel_path, FileAccessMode mode) override {
        if (mode != FileAccessMode::Read) {
            return nullptr;
        }
        if (auto pack = MatchesPack(rel_path)) {
            return std::make_unique<VirtualPackFile>(std::move(pack));
        }
        if (const auto cover = MatchesCover(rel_path)) {
            auto file = std::make_unique<Core::FileSys::HostFile>(*cover, mode, true);
            if (file->IsOpen()) {
                return file;
            }
        }
        return nullptr;
    }

    std::unique_ptr<IDirectory> OpenDir(std::string_view) override {
        return nullptr;
    }

    bool Stat(std::string_view rel_path, FileStat& out) override {
        if (const auto pack = MatchesPack(rel_path)) {
            VirtualPackFile(pack).Stat(out);
            return true;
        }
        if (const auto cover = MatchesCover(rel_path)) {
            Core::FileSys::HostFile file(*cover, FileAccessMode::Read, true);
            if (file.IsOpen()) {
                file.Stat(out);
                return true;
            }
        }
        return false;
    }

    bool IsReadOnly() const override {
        return true;
    }

    std::filesystem::path RootPath() const override {
        return g_songs;
    }

    std::optional<std::vector<u8>> ReadFile(std::string_view) const override {
        return std::nullopt;
    }

private:
    static std::shared_ptr<VirtualPack> MatchesPack(std::string_view rel_path) {
        // Only top-level PackN.psarc names can match; everything else falls through quickly.
        if (rel_path.size() < 11 || rel_path.find('/') != std::string_view::npos ||
            !SameName(rel_path.substr(0, 4), "Pack")) {
            return nullptr;
        }
        auto pack = Pack();
        return pack && SameName(rel_path, pack->name) ? pack : nullptr;
    }

    static std::optional<fs::path> MatchesCover(std::string_view rel_path) {
        if (rel_path.size() <= LooseCovers.size() ||
            !SameName(rel_path.substr(0, LooseCovers.size()), LooseCovers)) {
            return std::nullopt;
        }
        const auto pack = Pack();
        if (!pack) {
            return std::nullopt;
        }
        const auto it = pack->covers.find(AsciiUpper(rel_path));
        return it == pack->covers.end() ? std::nullopt : std::optional<fs::path>{it->second};
    }
};

} // namespace

void ConfigureSongFolders(const fs::path& game, const fs::path& songs, std::string_view title_id) {
    g_game = game;
    g_songs = songs;
    g_title_id = title_id;
}

std::shared_ptr<IBackend> SongFolderBackend(const fs::path& host_folder,
                                            const std::vector<std::shared_ptr<IBackend>>& lower) {
    if (g_songs.empty() || host_folder != g_game) {
        return nullptr;
    }
    {
        std::scoped_lock lock{g_lower_mutex};
        if (g_lower.empty()) {
            g_lower = lower;
        }
    }
    return std::make_shared<SongFolderFs>();
}

std::string SongFolderPackName() {
    const auto pack = g_songs.empty() ? nullptr : Pack();
    return pack ? pack->name : std::string{};
}

std::vector<std::string> SongFolderReport() {
    if (!g_songs.empty()) {
        Pack();
    }
    return g_report;
}

} // namespace SingStarHost
