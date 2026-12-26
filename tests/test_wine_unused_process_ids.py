#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run patch 1078's NtOpenProcess and the server's id allocator, both whole in
the patch's hunks, together.

- An id above every one handed out is refused without a request, with the
  status the server gives (STATUS_INVALID_CID) and a null handle.
- Every id the server hands out goes to the server at once, also after the
  table grew and after ids were freed and reused.
- The answers for every id a program can try are the same with the limit as
  without it (a server module that doesn't export it).
- The old side of the patch, the control, sends a request for every id."""
from pathlib import Path
import os
import re
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "wine/patches/1078-ntdll-refuse-process-ids-the-server-never-handed-out.patch"


def side(path, sign):
    """The new ('+') or old ('-') side of every hunk that changes path."""
    diff = PATCH.read_text().split("diff --git a/" + path + " ", 1)[1].split("\ndiff --git ", 1)[0]
    lines = []
    for hunk in diff.split("\n@@")[1:]:
        lines += [x[1:] for x in hunk.splitlines()[1:] if x.startswith((" ", sign)) or x == ""]
    return "\n".join(lines)


def function(source, signature):
    """The definition that starts with signature, through its closing brace."""
    match = re.search(r"^" + re.escape(signature), source, re.M)
    assert match, signature
    end = source.index("\n{", match.start()) + 2
    depth = 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


HARNESS = r'''
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#define WINAPI
#define WINE_INPROCESS_SERVER
#define DECLSPEC_EXPORT
#define STATUS_NO_MEMORY 0xc0000017
#define STATUS_INVALID_CID 0xc000000b
#define FALSE 0
typedef int BOOL;
typedef unsigned int NTSTATUS, ACCESS_MASK, ULONG;
typedef void *HANDLE;
typedef struct { ULONG Attributes; } OBJECT_ATTRIBUTES;
typedef struct { HANDLE UniqueProcess, UniqueThread; } CLIENT_ID;
#define HandleToULong(h) ((ULONG)(uintptr_t)(h))

/* the server's table, as in server/process.c */
struct ptid_entry { void *ptr; unsigned int next; };
static struct ptid_entry *ptid_entries;
static unsigned int used_ptid_entries, alloc_ptid_entries, next_free_ptid, last_free_ptid, num_free_ptids;
#define PTID_OFFSET 8
static unsigned int index_from_ptid(unsigned int id) { return id / 4; }
static unsigned int ptid_from_index(unsigned int index) { return index * 4; }
static void set_error( unsigned int err ) { abort(); }
@LIMIT@
@ALLOC@
@FREE@
static void *get_ptid_entry( unsigned int id )
{
    unsigned int index = index_from_ptid( id );
    if (index < PTID_OFFSET) return NULL;
    if (index - PTID_OFFSET >= used_ptid_entries) return NULL;
    return ptid_entries[index - PTID_OFFSET].ptr;
}

static const unsigned int *server_ptid_limit;
@NEVER@

struct request { unsigned int pid, access, attributes; };
struct answer { unsigned int handle; };
static unsigned int requests;
static unsigned int wine_server_call( void *ptr )
{
    struct request *req = ptr;
    struct answer *reply = (struct answer *)(req + 1);
    requests++;
    reply->handle = 0;
    if (!get_ptid_entry( req->pid )) return STATUS_INVALID_CID;
    reply->handle = 0x44;
    return 0;
}
#define wine_server_ptr_handle(h) ((HANDLE)(uintptr_t)(h))
#define SERVER_START_REQ(type) do { struct { struct request q; struct answer a; } r = {{0}}; \
    struct request *req = &r.q; const struct answer *reply = &r.a;
#define SERVER_END_REQ } while (0)
@OPEN@

static NTSTATUS open_id( unsigned int id )
{
    OBJECT_ATTRIBUTES attr = {0};
    CLIENT_ID cid = { (HANDLE)(uintptr_t)id, 0 };
    HANDLE handle = (HANDLE)1;
    NTSTATUS status = NtOpenProcess( &handle, 0x10, &attr, &cid );
    assert( !status == !!handle );
    return status;
}

int main(void)
{
    static unsigned int ids[3000];
    unsigned int i, id, highest = 0, scan;
    static int object;

#ifdef FIXED
    server_ptid_limit = pw_wineserver_ptid_limit();
    requests = 0;
    assert( open_id( PTID_OFFSET * 4 ) == STATUS_INVALID_CID && !requests );  /* before any id */
#endif
    for (i = 0; i < 40; i++)
    {
        ids[i] = alloc_ptid( &object );
        assert( !open_id( ids[i] ));  /* found as soon as it exists */
        assert( !open_id( ids[i] + 3 ));  /* the low bits don't count */
    }

    /* the game's scan */
    requests = 0;
    for (id = 900; id < 40000; id++) assert( open_id( id ) == STATUS_INVALID_CID );
    scan = requests;
    printf( "scan requests: %u\n", scan );
#ifndef FIXED
    assert( scan == 39100 );
#else
    assert( !scan );
    assert( open_id( ~0u ) == STATUS_INVALID_CID );

    /* the table grows, ids are freed and handed out again */
    for (; i < 3000; i++) { ids[i] = alloc_ptid( &object ); assert( !open_id( ids[i] )); }
    for (i = 0; i < 1000; i++) { free_ptid( ids[i * 2] ); assert( open_id( ids[i * 2] ) == STATUS_INVALID_CID ); }
    for (i = 0; i < 1500; i++) { id = alloc_ptid( &object ); assert( !open_id( id )); if (id > highest) highest = id; }
    assert( highest < *server_ptid_limit );

    /* the same answers as the server alone gives */
    for (id = 0; id < 40000; id++)
    {
        NTSTATUS status = open_id( id );
        server_ptid_limit = NULL;
        requests = 0;
        assert( open_id( id ) == status && requests == 1 );
        server_ptid_limit = pw_wineserver_ptid_limit();
    }
#endif
    return 0;
}
'''


def build_and_run(directory, name, sign, flags):
    process, server = side("server/process.c", sign), side("dlls/ntdll/unix/server.c", sign)
    opener = side("dlls/ntdll/unix/process.c", sign)
    fixed = sign == "+"
    limit = ""
    if fixed:
        limit = (re.search(r"^static unsigned int ptid_limit = .*;$", process, re.M).group(0) + "\n" +
                 function(process, "DECLSPEC_EXPORT const unsigned int *pw_wineserver_ptid_limit("))
    code = HARNESS
    for key, text in {
            "@LIMIT@": limit,
            "@ALLOC@": function(process, "unsigned int alloc_ptid("),
            "@FREE@": FREE,
            "@NEVER@": function(server, "BOOL server_ptid_never_used(") if fixed else "",
            "@OPEN@": function(opener, "NTSTATUS WINAPI NtOpenProcess(")}.items():
        code = code.replace(key, text)
    source, binary = Path(directory) / (name + ".c"), Path(directory) / name
    source.write_text(code)
    subprocess.run(shlex.split(os.environ.get("CC", "cc")) + flags +
                   ["-std=gnu11", "-O1", "-Wall", "-Wno-unused", "-o", str(binary), str(source)], check=True)
    return subprocess.run([str(binary)], check=True, capture_output=True, text=True).stdout.strip()


# free_ptid as in Wine's server/process.c; the patch leaves it alone.
FREE = r'''
void free_ptid( unsigned int id )
{
    unsigned int index = index_from_ptid( id );
    struct ptid_entry *entry = &ptid_entries[index - PTID_OFFSET];

    entry->ptr  = NULL;
    entry->next = 0;

    if (last_free_ptid) ptid_entries[last_free_ptid - PTID_OFFSET].next = index;
    else next_free_ptid = index;
    last_free_ptid = index;
    num_free_ptids++;
}
'''

if __name__ == "__main__":
    assert "pw_wineserver_ptid_limit" in (ROOT / "tools/build_wine_ps5.sh").read_text()
    assert 'dlsym( module, "pw_wineserver_ptid_limit" )' in side("dlls/ntdll/unix/server.c", "+")
    with tempfile.TemporaryDirectory() as directory:
        control = build_and_run(directory, "control", "-", [])
        fixed = build_and_run(directory, "fixed", "+", ["-DFIXED"])
    assert control == "scan requests: 39100" and fixed == "scan requests: 0", (control, fixed)
    print("unused process ids: refused without a request, every handed out id still found; "
          "the control without 1078 sends 39100 requests")
