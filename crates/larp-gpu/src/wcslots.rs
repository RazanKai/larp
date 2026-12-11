//! Copies of small taken buffers and buffer objects, each a slot of a buffer
//! shared with others in card memory the CPU maps.
//!
//! Each such copy was a buffer of its own in card memory, or a place of at
//! least 64 KiB in a shared slab. On this machine 3,372 taken-buffer copies
//! held 504 MB for 299 MB of title ranges, and 2,664 buffer-object copies
//! held 229 MB for 73 MB of objects. A copy of [`MOST`] bytes or less now
//! takes a slot of its length on [`ALIGN`] bytes in a buffer of [`CHUNK`]
//! bytes. The copy names the slot's place in it (`crate::shadow::Shadow`'s
//! base), so its views, copies and addresses lie in the slot.
//!
//! The buffer is in card memory the CPU maps (GPU_UPLOAD). The CPU mapping
//! is used to zero a slot taken again; uploads still go through the copy
//! queue, as the copies did before. This tree has no direct-write path.
//!
//! **Slots.** A slot is cut from the end of the last buffer, or a new one is
//! made when it does not fit. A slot let go (with its copy, which the lists
//! that use it hold until the card is done with them) goes to a free list of
//! its width, and the next copy of that width takes it, its bytes zeroed
//! first: a buffer is made zeroed, as a committed buffer of its own was.
//! The buffers are kept for the run: they hold at most the most bytes of
//! such copies alive at once, by width.
//!
//! **Alignment.** [`ALIGN`] is a multiple of 256 (a constant view's offset)
//! and of 12 and 16 (typed views of three and four 32-bit components, whose
//! first element is the offset over the element's bytes).

use std::collections::BTreeMap;
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};

use windows::Win32::Graphics::Direct3D12::ID3D12Resource;

/// The largest copy given a slot.
pub(crate) const MOST: u64 = 32 << 10;
/// A slot's place and width are multiples of this.
pub(crate) const ALIGN: u64 = 768;
/// The bytes of a shared buffer.
const CHUNK: u64 = 4 << 20;

/// A slot's width for a copy of `len` bytes.
pub(crate) fn width(len: u64) -> u64 {
    len.max(1).next_multiple_of(ALIGN)
}

struct Chunk {
    buffer: ID3D12Resource,
    data: *mut u8,
    /// The first byte not cut yet.
    next: u64,
}

#[derive(Default)]
struct Slots {
    chunks: Vec<Chunk>,
    /// Slots let go, by width: the buffer's index and the slot's place.
    free: BTreeMap<u64, Vec<(usize, u64)>>,
}

// SAFETY: the mappings live for the run (the buffers are never let go);
// a slot's bytes are written by its copy's holder only.
unsafe impl Send for Slots {}

static SLOTS: Mutex<Option<Slots>> = Mutex::new(None);

/// Slots alive, their widths, and their title bytes, for the memory line.
static LIVE: [AtomicU64; 2] = [const { AtomicU64::new(0) }; 2];
static TITLE_BYTES: AtomicU64 = AtomicU64::new(0);
/// Chunks made and their bytes, and new slots cut versus reused.
static CHUNKS: [AtomicU64; 2] = [const { AtomicU64::new(0) }; 2];
static NEW_SLOTS: AtomicU64 = AtomicU64::new(0);
static REUSED: AtomicU64 = AtomicU64::new(0);

/// A copy's slot: given back when it goes.
pub(crate) struct Slot {
    chunk: usize,
    at: u64,
    width: u64,
    len: u64,
}

impl Slot {
    /// The slot's place in its buffer.
    pub(crate) fn at(&self) -> u64 {
        self.at
    }

    /// The slot's bytes.
    pub(crate) fn width(&self) -> u64 {
        self.width
    }
}

impl Drop for Slot {
    fn drop(&mut self) {
        LIVE[0].fetch_sub(1, Ordering::Relaxed);
        LIVE[1].fetch_sub(self.width, Ordering::Relaxed);
        TITLE_BYTES.fetch_sub(self.len, Ordering::Relaxed);
        let mut slots = SLOTS.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(s) = slots.as_mut() {
            s.free.entry(self.width).or_default().push((self.chunk, self.at));
        }
    }
}

/// A slot for a copy of `len` bytes ([`MOST`] at most): the slot and its
/// buffer. `None` where no buffer of card memory the CPU maps can be made
/// (`make`, given the bytes to make).
pub(crate) fn take(len: u64, make: impl FnOnce(u64) -> Option<(ID3D12Resource, *mut u8)>) -> Option<(Slot, ID3D12Resource)> {
    if len > MOST {
        return None;
    }
    let width = width(len);
    let mut guard = SLOTS.lock().unwrap_or_else(|e| e.into_inner());
    let slots = guard.get_or_insert_with(Slots::default);
    let (slot, buffer) = if let Some((chunk, at)) = slots.free.get_mut(&width).and_then(Vec::pop) {
        let c = &slots.chunks[chunk];
        // SAFETY: the slot lies in the buffer's mapping; no list uses it
        // any more (its last copy went after them).
        unsafe { std::ptr::write_bytes(c.data.add(at as usize), 0, width as usize) };
        let slot = Slot { chunk, at, width, len };
        REUSED.fetch_add(1, Ordering::Relaxed);
        (slot, c.buffer.clone())
    } else {
        let fits = slots.chunks.last().is_some_and(|c| c.next + width <= CHUNK);
        if !fits {
            let (buffer, data) = make(CHUNK)?;
            if data.is_null() {
                return None;
            }
            slots.chunks.push(Chunk { buffer, data, next: 0 });
            CHUNKS[0].fetch_add(1, Ordering::Relaxed);
            CHUNKS[1].fetch_add(CHUNK, Ordering::Relaxed);
        }
        let chunk = slots.chunks.len() - 1;
        let c = &mut slots.chunks[chunk];
        let at = c.next;
        c.next += width;
        let slot = Slot { chunk, at, width, len };
        NEW_SLOTS.fetch_add(1, Ordering::Relaxed);
        (slot, c.buffer.clone())
    };
    LIVE[0].fetch_add(1, Ordering::Relaxed);
    LIVE[1].fetch_add(width, Ordering::Relaxed);
    TITLE_BYTES.fetch_add(len, Ordering::Relaxed);
    Some((slot, buffer))
}

/// Slots alive, their allocated bytes, title bytes, chunks and chunk bytes,
/// new slots cut, slots reused (for the memory line).
#[cfg(feature = "diagnostics")]
pub(crate) fn counts() -> [u64; 6] {
    [
        LIVE[0].load(Ordering::Relaxed),
        LIVE[1].load(Ordering::Relaxed),
        TITLE_BYTES.load(Ordering::Relaxed),
        CHUNKS[0].load(Ordering::Relaxed),
        CHUNKS[1].load(Ordering::Relaxed),
        NEW_SLOTS.load(Ordering::Relaxed),
    ]
}

/// Slots reused since the start; reported beside [`counts`].
#[cfg(feature = "diagnostics")]
pub(crate) fn reused() -> u64 {
    REUSED.load(Ordering::Relaxed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_slots_width_is_on_constant_and_typed_view_offsets() {
        for len in [1, 4, 32, 324, 1040, 4096, MOST] {
            let w = width(len);
            assert!(w >= len);
            assert!(w.is_multiple_of(256) && w.is_multiple_of(12) && w.is_multiple_of(16), "{len}: {w}");
        }
        assert_eq!(width(4096), 4608);
        assert_eq!(width(1040), 1536);
        assert_eq!(width(0), ALIGN);
        // Copies past the most are not given a slot.
        assert!(take(MOST + 1, |_| None).is_none());
    }
}
