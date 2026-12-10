import math
from typing import Optional

def _tok(s: str):
    return [t for t in s.lower().replace("\n", " ").split() if t.strip()]

def compactness_words(text: str) -> int:
    return len(_tok(text))

def bleu(candidate: str, reference: str) -> float:
    try:
        import sacrebleu
        # SacreBLEU returns score in [0,100]
        score = sacrebleu.sentence_bleu(candidate, [reference]).score
        return float(score / 100.0)
    except Exception:
        # Fallback: unigram precision BLEU-1 w/ brevity penalty
        cand = _tok(candidate)
        ref = _tok(reference)
        if not cand or not ref:
            return 0.0
        ref_counts = {}
        for w in ref:
            ref_counts[w] = ref_counts.get(w, 0) + 1
        used = {}
        match = 0
        for w in cand:
            used[w] = used.get(w, 0) + 1
            if used[w] <= ref_counts.get(w, 0):
                match += 1
        precision = match / len(cand)
        bp = 1.0 if len(cand) > len(ref) else math.exp(1 - (len(ref) / max(1, len(cand))))
        return float(bp * precision)

def rouge_l(candidate: str, reference: str) -> float: # ROUGE-L F1 via rouge-score (returns in [0,1]).
    try:
        from rouge_score import rouge_scorer
        scorer = rouge_scorer.RougeScorer(["rougeL"], use_stemmer=True)
        scores = scorer.score(reference, candidate)
        return float(scores["rougeL"].fmeasure)
    except Exception:
        # Fallback: simple LCS-based ROUGE-L F1
        c = _tok(candidate)
        r = _tok(reference)
        if not c or not r:
            return 0.0
        m, n = len(r), len(c)
        dp = [[0]*(n+1) for _ in range(m+1)]
        for i in range(1, m+1):
            for j in range(1, n+1):
                if r[i-1] == c[j-1]:
                    dp[i][j] = dp[i-1][j-1] + 1
                else:
                    dp[i][j] = dp[i-1][j] if dp[i-1][j] >= dp[i][j-1] else dp[i][j-1]
        lcs = dp[m][n]
        prec = lcs / len(c)
        rec = lcs / len(r)
        return float(0.0) if (prec + rec) == 0 else float(2 * prec * rec / (prec + rec))

def meteor(candidate: str, reference: str) -> float:
    try:
        from nltk.translate.meteor_score import meteor_score
        # meteor_score expects tokenized strings
        return float(meteor_score([reference.split()], candidate.split()))
    except Exception:
        # Fallback: unigram match F-mean (rough)
        c = _tok(candidate)
        r = _tok(reference)
        if not c or not r:
            return 0.0
        rset = set(r)
        match = sum(1 for w in c if w in rset)
        prec = match / len(c)
        rec = match / len(r)
        return float(0.0) if (prec + rec) == 0 else float(10 * prec * rec / (rec + 9 * prec))

class PerplexityScorer:
    def __init__(self, model_name: str = "gpt2", device: str = "cpu"):
        from transformers import AutoModelForCausalLM, AutoTokenizer
        import torch

        self.device = device
        self.tok = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModelForCausalLM.from_pretrained(model_name).to(device)
        self.model.eval()
        self.torch = torch

    @staticmethod
    def _exp(x: float) -> float:
        try:
            return math.exp(x)
        except OverflowError:
            return float("inf")

    def perplexity(self, text: str) -> Optional[float]:
        text = (text or "").strip()
        if not text:
            return None
        torch = self.torch
        enc = self.tok(text, return_tensors="pt")
        input_ids = enc["input_ids"].to(self.device)
        with torch.no_grad():
            out = self.model(input_ids=input_ids, labels=input_ids)
            loss = float(out.loss)
        return self._exp(loss)
