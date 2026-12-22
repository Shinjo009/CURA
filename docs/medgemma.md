# MedGemma 2 in CURA

MedGemma 2 runs on Supershyft's own GPU server. CURA sends it uploaded report pages and its own answers;
nothing goes to Google or Hugging Face at run time. It never writes what a member reads.

## What it does

| Switch | What it does | Default |
|---|---|---|
| `MEDGEMMA_REPORT_READING=true` | Reads uploaded reports. The rule-based reader runs first; MedGemma only adds tests it missed, and any value not printed in the report is dropped. | off |
| `DOCUMENT_OCR_PROVIDER=medgemma` | Reads scanned (photo) PDF pages. Needs `MEDGEMMA_REPORT_READING=true`. | none |
| `MEDGEMMA_ANSWER_CHECK=shadow` | After each AI answer, checks its numbers against the member's stored results in the background. Logs only a count. Members see no change. | off |

## 1. GPU server (one time)

- Small model `google/medgemma-2-E4B-it`: one 24 GB GPU (for example L4 or RTX 4090).
- Large model `google/medgemma-2-26B-A4B-it`: one 80 GB GPU (A100 or H100).
- Put it in an India region, in the same private network as the CURA server if possible.

On Hugging Face, open the model page and accept Google's terms (Health AI Developer Foundations). Then on the GPU server only:

```bash
pip install -U vllm huggingface_hub
export HF_TOKEN=...            # type it on the server. Never in chat, git or CURA's .env
hf download google/medgemma-2-E4B-it --local-dir /models/medgemma-2-E4B-it
unset HF_TOKEN                  # not needed after the download

MEDGEMMA_KEY=$(openssl rand -hex 32); echo "$MEDGEMMA_KEY"   # save it: this is MEDGEMMA_API_KEY
vllm serve /models/medgemma-2-E4B-it \
  --served-model-name google/medgemma-2-E4B-it \
  --api-key "$MEDGEMMA_KEY" \
  --host 0.0.0.0 --port 8000 --max-model-len 16384 \
  --limit-mm-per-prompt '{"image":1,"audio":0}'
```

Keep request logging off so prompts (health data) stay out of the GPU server's logs: recent vLLM versions log no prompts unless `--enable-log-requests` is added, so don't add it. Open port 8000 only to the
CURA server's address, or put it behind https.

## 2. CURA server `.env`

```
MEDGEMMA_BASE_URL=http://10.0.0.5:8000      # private address, or https://... Plain http to a public address is refused.
MEDGEMMA_API_KEY=<the vLLM --api-key value>
MEDGEMMA_MODEL=google/medgemma-2-E4B-it
MEDGEMMA_REPORT_READING=false
MEDGEMMA_ANSWER_CHECK=off
```

Then `python scripts/check_medgemma.py` (made-up data only). Turn the switches on one at a time.

## Before members rely on it

- Report reading: run 100 real reports (names removed), compare values with the lab's own data, and have a doctor check mismatches.
- Answer check: leave it on `shadow` for a few weeks and read the `medgemma_answer_check` counts.
- Google's terms: outputs are not for diagnosis or treatment decisions; mental health use is excluded; it was evaluated mainly in English.
