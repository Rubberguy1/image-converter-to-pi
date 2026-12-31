//! Undo and redo by keeping whole (cheap to clone) states.

/// Steps kept.
const LIMIT: usize = 200;
/// Edits with the same tag this close together are one step.
const MERGE_SECS: f64 = 0.7;

pub struct History<T> {
    now: T,
    rev: u64,
    saved: u64,
    next: u64,
    past: Vec<(u64, T)>,
    future: Vec<(u64, T)>,
    last: Option<(String, f64)>,
}

impl<T: Clone + PartialEq> History<T> {
    /// Starts out saved.
    pub fn new(state: T) -> Self {
        History { now: state, rev: 0, saved: 0, next: 1, past: vec![], future: vec![], last: None }
    }
    pub fn get(&self) -> &T {
        &self.now
    }
    /// Changes with every edit, undo and redo.
    pub fn rev(&self) -> u64 {
        self.rev
    }
    pub fn is_dirty(&self) -> bool {
        self.rev != self.saved
    }
    /// State `rev` is what's on disk (it may no longer be the current one).
    pub fn mark_saved(&mut self, rev: u64) {
        self.saved = rev;
        self.last = None;
    }
    /// Never saved anywhere.
    pub fn mark_unsaved(&mut self) {
        self.saved = u64::MAX;
    }
    pub fn can_undo(&self) -> bool {
        !self.past.is_empty()
    }
    pub fn can_redo(&self) -> bool {
        !self.future.is_empty()
    }

    /// Change the state as one undo step; nothing happens if `f` changes nothing.
    /// Quick successive edits with the same non-empty tag merge. `t` in seconds.
    pub fn edit(&mut self, tag: &str, t: f64, f: impl FnOnce(&mut T)) {
        let mut next = self.now.clone();
        f(&mut next);
        if next == self.now {
            return;
        }
        let merge = self.rev != self.saved
            && self.can_undo()
            && self.last.as_ref().is_some_and(|(last, at)| !tag.is_empty() && last == tag && t - at < MERGE_SECS);
        let old = std::mem::replace(&mut self.now, next);
        if !merge {
            self.past.push((self.rev, old));
            if self.past.len() > LIMIT {
                self.past.remove(0);
            }
        }
        self.rev = self.next;
        self.next += 1;
        self.future.clear();
        self.last = Some((tag.to_owned(), t));
    }

    pub fn undo(&mut self) {
        if let Some((rev, state)) = self.past.pop() {
            self.future.push((self.rev, std::mem::replace(&mut self.now, state)));
            self.rev = rev;
            self.last = None;
        }
    }
    pub fn redo(&mut self) {
        if let Some((rev, state)) = self.future.pop() {
            self.past.push((self.rev, std::mem::replace(&mut self.now, state)));
            self.rev = rev;
            self.last = None;
        }
    }
}
