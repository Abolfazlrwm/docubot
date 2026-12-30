# Retrieval evaluation, version 2

240 questions about 16 public articles, half in English and half in Persian.
[dev.json](dev.json) is for tuning and regression checks.
[test.json](test.json) is held out.

| Split | Articles | Pages | Answerable | No answer |
| --- | ---: | ---: | ---: | ---: |
| dev | 8 | 63 | 104 | 16 |
| test | 8 | 73 | 104 | 16 |

A page is one section of an article, usually a few paragraphs. The splits are
indexed separately and share no article, not even as a translation. Pages
within a split are meant to be easy to confuse. For example, StatefulSets
round a `maxUnavailable` percentage up while Deployments round it down.

In each language, 8 of the 52 answerable questions are about an article in the
other language. 17 dev questions and 16 test questions need two pages.

## Labels

`evidence` names each page that answers the question and quotes the relevant
sentence. `near_miss` is a related page that does not answer it. If the split
has no answer, `evidence` is empty and `unanswerable_reason` says what is
missing.

To check a label, open the page's `source` link. It points to the original
lines at a fixed commit. One annotator wrote the questions and labels, and
nobody else has reviewed them. Report mistakes with the question's `id`.

## Using the test split

Tune on dev. When a change is finished, run the CI workflow with `held_out`
selected and report the result even if it is worse. Do not reword a question
because a model missed it. A label may change only if the source text proves it
wrong. Correct it in its own commit and rerun every mode.

## Scores

- Recall@k averages the fraction of relevant pages found in the first k chunks.
  A question with two relevant pages can reach only 0.5 at k=1, so the highest
  possible Recall@1 is 0.918 on dev and 0.923 on test.
- MRR@5 averages the reciprocal rank of the first relevant page.
- nDCG@5 uses binary relevance and rewards every relevant page near the top.
- Several chunks from one page take up positions, but the page counts once.
- Questions without an answer are left out of these averages. The reports count
  how many returned no passages at all, next to the same count for the rest.
- `near_miss_first` counts answerable questions where the related page came
  before every page with the answer.

## Limits

Both splits come from the same two publishers and share themes such as licences
and codes of conduct. The test articles are unseen, but they are not a new
domain, and the questions are not user traffic. The evaluation starts with
clean page text. It does not cover extraction, latency or generated answers.

## Sources and license

The page text is based on:

- [Open Source Guides](https://github.com/github/opensource.guide/tree/89d10cba4fac10de4713583183bda724f4ea2ce6),
  © Open Source Guides authors
- [Kubernetes documentation](https://github.com/kubernetes/website/tree/78a6cd19166cf703ffea32d4a9920de7d3eae994),
  © The Kubernetes Authors

Both are used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
which also covers the text under `documents` here. It was modified: only some
sections are included, without markup, links, images, asides, emoji or one
example that names individuals. The authors do not endorse this project. The
questions and labels are covered by the [MIT license](../../LICENSE).
