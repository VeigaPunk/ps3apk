#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Static regression guard for ARM64 JIT publication order.

The #20216/#20227 crash class is a freshly written instruction becoming reachable before
its instruction-cache maintenance completed. The behavioural proof is the device probe in
icache_probe.c; this script pins the source ordering so a later refactor cannot silently
move a flush after a publish or reintroduce a DSB/ISB-only barrier on an AArch64 path.
"""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def between(text: str, start: str, end: str, name: str) -> str:
    begin = text.find(start)
    if begin < 0:
        raise AssertionError(f"{name}: start marker not found: {start!r}")
    stop = text.find(end, begin + len(start))
    if stop < 0:
        raise AssertionError(f"{name}: end marker not found: {end!r}")
    return text[begin:stop]


def after_first(haystack: str, needle: str, marker: str, name: str) -> None:
    pos = haystack.find(needle)
    if pos < 0:
        raise AssertionError(f"{name}: missing {needle!r}")
    mark = haystack.find(marker)
    if mark < 0:
        raise AssertionError(f"{name}: missing {marker!r}")
    if not pos < mark:
        raise AssertionError(f"{name}: {needle!r} is not before {marker!r}")


class PublicationOrder(unittest.TestCase):
    def test_ubertrampoline_flushes_before_publish(self):
        text = read("rpcs3/Emu/Cell/SPUCommonRecompiler.cpp")
        body = between(text, "spu_function_t spu_runtime::rebuild_ubertrampoline", "spu_function_t spu_runtime::find", "rebuild_ubertrampoline")
        flush = body.find("flushInstructionCache(wxptr, raw - wxptr)")
        cas = body.find("stuff_it->trampoline.compare_and_swap(nullptr, result)")
        install = body.find("Install ubertrampoline")
        self.assertGreaterEqual(flush, 0, "ubertrampoline flush missing")
        self.assertGreater(cas, flush, "ubertrampoline is published before its icache flush")
        self.assertGreater(install, flush, "dispatcher installed before icache flush")

    def test_branch_patchpoint_flushes_before_return(self):
        text = read("rpcs3/Emu/Cell/SPUCommonRecompiler.cpp")
        body = between(text, "spu_function_t spu_runtime::make_branch_patchpoint", "spu_recompiler_base::spu_recompiler_base", "make_branch_patchpoint")
        after_first(body, "flushInstructionCache(patch_fn, raw - patch_fn)", "return reinterpret_cast<spu_function_t>(patch_fn);", "make_branch_patchpoint")

    def test_in_place_patchpoints_flush_after_store(self):
        text = read("rpcs3/Emu/Cell/SPUCommonRecompiler.cpp")
        dispatch = between(text, "void spu_recompiler_base::dispatch", "void spu_recompiler_base::branch(", "dispatch")
        self.assertGreaterEqual(dispatch.find("flushInstructionCache(rip, 16)"), 0, "dispatch patchpoint flush missing")
        self.assertGreaterEqual(dispatch.find("spu_patchpoint_set_direct(rip, 0)"), 0, "dispatch direct-slot clear missing")
        branch = between(text, "void spu_recompiler_base::branch(", "void spu_recompiler_base::old_interpreter(", "branch")
        self.assertGreaterEqual(branch.find("flushInstructionCache(rip, 16)"), 0, "branch patchpoint flush missing")
        self.assertGreaterEqual(branch.find("spu_patchpoint_set_direct(rip, reinterpret_cast<u64>(func))"), 0, "direct branch slot missing")
        # The direct-slot helper must flush the slot after writing it.
        helper = between(text, "static void spu_patchpoint_set_direct", "void spu_recompiler_base::dispatch", "spu_patchpoint_set_direct")
        store = helper.find("atomic_storage<u32>::release")
        flush = helper.find("flushInstructionCache(slot, 4)")
        self.assertGreaterEqual(store, 0, "direct slot store missing")
        self.assertGreater(flush, store, "direct slot flushed before store")

    def test_no_bare_barrier_publish_left(self):
        for rel in ("rpcs3/Emu/Cell/SPUCommonRecompiler.cpp", "rpcs3/Emu/Cell/SPULLVMRecompiler.cpp"):
            text = read(rel)
            self.assertNotIn('asm("ISB")', text, f"{rel}: bare ISB after code publication")
            self.assertNotIn('asm("DSB ISH")', text, f"{rel}: bare DSB ISH after code publication")

    def test_llvm_memory_managers_flush_in_finalize(self):
        text = read("Utilities/JITLLVM.cpp")
        for marker, end in (
            ("struct MemoryManager1 : llvm::RTDyldMemoryManager", "struct MemoryManager2 : llvm::RTDyldMemoryManager"),
            ("struct MemoryManager2 : llvm::RTDyldMemoryManager", "struct mapped_object"),
        ):
            body = between(text, marker, end, marker)
            finalize = body[body.find("bool finalizeMemory"):]
            self.assertGreaterEqual(finalize.find("flushInstructionCache"), 0, f"{marker}: no icache flush in finalizeMemory")
            flush = finalize.find("flushInstructionCache")
            clear = finalize.find("m_code_ranges.clear()")
            self.assertGreater(clear, flush, f"{marker}: ranges cleared before flushing")

    def test_asmjit_add_flushes_copied_code(self):
        text = read("Utilities/JITASM.cpp")
        body = between(text, "void* jit_runtime_base::_add", "jit_runtime::jit_runtime()", "jit_runtime_base::_add")
        copy = body.rfind("std::memcpy")
        flush = body.find("flushInstructionCache(p, utils::align<usz>(codeSize, align))")
        ret = body.find("return p;")
        self.assertGreaterEqual(copy, 0, "no section copy in _add")
        self.assertGreater(flush, copy, "_add flushes before copying")
        self.assertGreater(ret, flush, "_add returns before flushing")
        fin = between(text, "void jit_runtime::finalize()", "jit_runtime_base& asmjit::get_global_runtime", "jit_runtime::finalize")
        self.assertGreaterEqual(fin.find("flushInstructionCache(code_ptr"), 0, "restored snapshot is not flushed")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PublicationOrder)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
