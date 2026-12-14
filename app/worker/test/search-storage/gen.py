import json, os, random, sys
# gen.py ROOT N BYTES_PER_FILE SEED : synthetic text corpus with planted terms
root, n, size, seed = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
SYL = ["ba", "de", "ri", "mo", "tu", "ka", "le", "ni", "po", "sa", "ve", "lo", "mi", "ra", "to", "fe", "gu", "ha", "ji", "no"]
g = random.Random(seed)
WORDS = sorted({"".join(g.choice(SYL) for _ in range(g.randint(2, 4))) for _ in range(2000)})
pick = random.Random(seed + 1)
idx = list(range(n))
common = set(pick.sample(idx, min(500, n // 4)))          # "quillfeather": ~500 files (n/4 when n is small)
rare = pick.choice([i for i in idx if i not in common])  # "quasarbloom": 1 file
inv = set(pick.sample(idx, 20))                          # "INV-77": 20 files; decoys INV-770x / INV 77 elsewhere
decoy = set(pick.sample(idx, 40)) - inv
for i in idx:
    rel = f"corpus/f{i // 1000:03d}/{(i // 50) % 20:02d}/doc{i:06d}.txt"
    r = random.Random(f"{seed}:{i}")
    words, k = [], 0
    target = int(size * (0.5 + r.random()))
    while k < target:
        w = r.choice(WORDS); words.append(w); k += len(w) + 1
    if i in common: words.insert(r.randrange(len(words)), "quillfeather")
    if i == rare: words.insert(r.randrange(len(words)), "quasarbloom")
    if i in inv: words.insert(r.randrange(len(words)), "INV-77")
    if i in decoy: words.insert(r.randrange(len(words)), r.choice(["INV-7701", "INV 77", "INV-78"]))
    p = os.path.join(root, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write("\n".join(" ".join(words[j:j + 12]) for j in range(0, len(words), 12)) + "\n")
print(json.dumps({"files": n, "common": len(common), "rare": 1, "inv": len(inv)}))
