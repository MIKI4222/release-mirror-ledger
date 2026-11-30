# Release Mirror Ledger

Release Mirror Ledger is a standalone GenLayer Intelligent Contract for teams that publish Python distributions to GitHub Releases and PyPI. It records the SHA-256 and byte size reported by both channels for an exact file and maintains a versioned audit trail of matches, discrepancies, and PyPI yanks. CI jobs and downstream contracts can use a read-only check that binds the expected hash to the current revision and a caller-defined freshness threshold.

The leader and each validator independently fetch both sources. The Equivalence Principle compares the normalized digests, byte sizes, and yank flag. Incidental JSON differences are ignored, while two nodes reporting different hashes cannot agree just because their verdict is both `divergent`. After consensus, changed evidence appends an immutable revision and identical evidence advances the check timestamp. Unavailable sources cannot refresh it.

The repository includes a single deployable source file, GenLayer Direct Mode tests with independent validator outcomes, and a Studio walkthrough for two public releases. Poetry 2.3.2 demonstrates matching mirror metadata. YTSage 5.6.5 demonstrates a same-named wheel with different SHA-256 values and byte sizes. Both examples were verified against the publication APIs.
