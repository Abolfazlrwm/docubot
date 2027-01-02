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

## Results

One [CI run](https://github.com/Abolfazlrwm/docubot/actions/runs/52965030439)
scored both splits with multilingual MiniLM and the default settings. Every
ranking is in [dev-results.json](dev-results.json) and
[test-results.json](test-results.json). The reports also record the CPU, the
time per question and the peak memory.

| Split | Mode | Recall@1 | Recall@3 | Recall@5 | MRR@5 | nDCG@5 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| dev | `vector` | 0.5962 | 0.7740 | 0.8365 | 0.7418 | 0.7533 |
| dev | `keyword` | 0.5865 | 0.6490 | 0.6827 | 0.6585 | 0.6510 |
| dev | `hybrid` | 0.6827 | 0.8654 | 0.9327 | 0.8258 | 0.8444 |
| dev | `hybrid`, reranked | 0.8510 | 0.9567 | 0.9615 | 0.9503 | 0.9432 |
| test | `vector` | 0.6490 | 0.8750 | 0.8846 | 0.7949 | 0.8075 |
| test | `keyword` | 0.5865 | 0.6971 | 0.7019 | 0.6859 | 0.6721 |
| test | `hybrid` | 0.6538 | 0.8606 | 0.9519 | 0.8112 | 0.8402 |
| test | `hybrid`, reranked | 0.8510 | 0.9519 | 0.9808 | 0.9442 | 0.9508 |
| test, English | `vector` | 0.6827 | 0.9231 | 0.9327 | 0.8301 | 0.8496 |
| test, English | `keyword` | 0.6250 | 0.7115 | 0.7115 | 0.7051 | 0.6936 |
| test, English | `hybrid` | 0.6731 | 0.9135 | 0.9808 | 0.8426 | 0.8729 |
| test, English | `hybrid`, reranked | 0.8654 | 0.9615 | 0.9808 | 0.9558 | 0.9588 |
| test, Persian | `vector` | 0.6154 | 0.8269 | 0.8365 | 0.7596 | 0.7653 |
| test, Persian | `keyword` | 0.5481 | 0.6827 | 0.6923 | 0.6667 | 0.6507 |
| test, Persian | `hybrid` | 0.6346 | 0.8077 | 0.9231 | 0.7798 | 0.8075 |
| test, Persian | `hybrid`, reranked | 0.8365 | 0.9423 | 0.9808 | 0.9327 | 0.9428 |

The reranked mode scores ten hybrid hits and keeps five. The cross-encoder can
swap close scores on another CPU: two runs of the same code gave a dev MRR@5 of
[0.8421](https://github.com/Abolfazlrwm/docubot/actions/runs/52909023477) and
[0.8438](https://github.com/Abolfazlrwm/docubot/actions/runs/52910236180).

Persian questions score lower than English ones, except with vector search on
dev. The labelled near miss came before every correct page for 5 of the 104
answerable test questions with vector search, 6 with hybrid search and 3 after
reranking.

### Changes so far

| Change | Mode | Split | Recall@5 | MRR@5 | nDCG@5 |
| --- | --- | --- | ---: | ---: | ---: |
| [Every word required](https://github.com/Abolfazlrwm/docubot/actions/runs/52831993865) | `hybrid` | dev | 0.7500 | 0.6175 | 0.6390 |
| | `hybrid` | test | 0.7740 | 0.6771 | 0.6808 |
| [30% of the content words](https://github.com/Abolfazlrwm/docubot/actions/runs/52909023477) | `hybrid` | dev | 0.8654 | 0.7638 | 0.7801 |
| | `hybrid` | test | 0.8942 | 0.7998 | 0.8130 |
| [Rerank the same five hits](https://github.com/Abolfazlrwm/docubot/actions/runs/52909023477) | reranked | dev | 0.8654 | 0.8421 | 0.8423 |
| | reranked | test | 0.8942 | 0.8774 | 0.8758 |
| [Rerank ten candidates](https://github.com/Abolfazlrwm/docubot/actions/runs/52924408593) | reranked | dev | 0.9279 | 0.8881 | 0.8928 |
| | reranked | test | 0.9279 | 0.9066 | 0.9065 |
| [Chunks of 550 characters](https://github.com/Abolfazlrwm/docubot/actions/runs/52965030439) | `hybrid` | dev | 0.9327 | 0.8258 | 0.8444 |
| | `hybrid` | test | 0.9519 | 0.8112 | 0.8402 |
| | reranked | dev | 0.9615 | 0.9503 | 0.9432 |
| | reranked | test | 0.9808 | 0.9442 | 0.9508 |

The first run was also the first look at test. Its [rankings](https://github.com/Abolfazlrwm/docubot/blob/4afff2d3733a0a0aa1eff0a955c23849f8524967/evaluation/v2/test-results.json)
are in the history. Keyword search returned nothing on dev and matched one test
question, so hybrid added almost nothing to vector search.

The second change also folds Persian spelling variants. The 30% share and the
ten candidates were chosen on dev and the original corpus. Test was scored once
after each change was final. Between the first and second run, hybrid nDCG@5 on
test rose for 32 questions and fell for 11.

Chunks used to hold up to 1000 characters, more than the embedding model reads.
The last change also lowers the share to 25%, because a shorter chunk contains
fewer of the words. On test, vector search gained the most: its nDCG@5 rose from
0.6773 to 0.8075. Hybrid search found more of the pages, but its first hit was
right no more often than before. Its nDCG@5 rose for 19 questions and fell for 15,
so that part of the gain may be chance.

## Persian PDFs

The evaluation starts with clean text. A separate check typeset the 32 Persian
dev pages with ten tools and fonts and read the files back, once with the pypdf
code of release 1.7.0 and once with the current reader. "Words" is the share of
source words found again after the spelling folding of keyword search. nDCG@5 is
for hybrid search on the 52 Persian questions, averaged over nine chunk sizes
from 800 to 1200 characters, with exact vector search
([run](https://github.com/Abolfazlrwm/docubot/actions/runs/52959871863)). The
default was 1000 at the time. The source text itself scores 0.740.

| Made with | Words, 1.7.0 | Words, now | nDCG@5, 1.7.0 | nDCG@5, now |
| --- | ---: | ---: | ---: | ---: |
| Word, B Nazanin | 0.853 | 0.994 | 0.759 | 0.745 |
| Word, Tahoma | 0.851 | 0.994 | 0.752 | 0.740 |
| Word, Arial | 0.917 | 0.989 | 0.728 | 0.736 |
| macOS | 0.546 | 0.996 | 0.521 | 0.736 |
| Chrome | 0.148 | 0.994 | 0.661 | 0.739 |
| LibreOffice | 0.944 | 0.995 | 0.728 | 0.745 |
| WeasyPrint | 0.822 | 0.996 | 0.765 | 0.739 |
| ReportLab | 0.023 | 0.990 | 0.628 | 0.747 |
| XeLaTeX | 0.042 | 0.999 | 0.416 | 0.737 |
| Typst | 0.724 | 0.990 | 0.641 | 0.728 |

The scores hide the worst error: 1.7.0 read almost every Persian number of two
or more digits backwards. A damaged text can still score as well as a correct
one. The differences for Word, LibreOffice and WeasyPrint are within the noise.

The scripts for this check are not in the repository. One page from seven of the
tools is a [regression test](../../tests/files/persian). In every one of those
files, 1.7.0 turned ۱۴ days into ۴۱.

## Many users in one table

Each split is indexed alone. A separate check filled one table with 100,000
chunks of the Kubernetes docs and the Open Source Guides in many languages, gave
four users between 1,000 and 30,000 of them and asked the 120 dev questions
([run](https://github.com/Abolfazlrwm/docubot/actions/runs/52990010505)).
"Found" is the share of the five closest chunks that vector search returned among
its first five, "worst" the lowest share for one question. The time is the median
for a hybrid search without embedding the question. For the current version, the
table was first rewritten in its new layout.

| Chunks of the user | Found, 1.8.0 | Worst | Found, now | Worst | Time, 1.8.0 | Time, now |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,075 | 1.000 | 1.0 | 1.000 | 1.0 | 8.3 ms | 6.6 ms |
| 3,016 | 1.000 | 1.0 | 1.000 | 1.0 | 12.6 ms | 8.7 ms |
| 9,969 | 0.913 | 0.0 | 1.000 | 1.0 | 14.1 ms | 19.4 ms |
| 29,854 | 0.913 | 0.0 | 1.000 | 1.0 | 11.9 ms | 31.7 ms |

The average scores hardly change. For the user with 9,969 chunks, hybrid nDCG@5
was 0.7244 before and after. What disappears are questions for which vector
search found none of the closest chunks.

The last user has more than 20,000 chunks and still gets the approximate index.
Its quality depends on how the index was built, so a
[second run](https://github.com/Abolfazlrwm/docubot/actions/runs/52988568238)
built it five times. With the candidate list of 1.8.0, every build returned at most
two of the five closest chunks for one to three questions. With the current list,
four builds had no such question and one build had one.

## Answers

[answers.json](answers.json) lists the key facts of a correct answer to each of the
208 answerable questions, with the wordings that count. Every fact is in the
evidence, and the question gives none of them away. The labels were written before
a model had answered the questions.

[evaluate_answers.py](../../scripts/evaluate_answers.py) asks each question in a new
conversation, through the same service as the API. No model judges the reply:

- It is correct if it has every key fact, is in the language of the question and
  does not open with the wrong "yes" or "no".
- It cites the evidence if a citation leads to a page that answers the question.
- If the pages have no answer, it has to say so.

A reply that adds something false to the key facts still counts as correct. One that
reaches the token limit before its end counts as wrong.

[language_requests.json](language_requests.json) has 16 more questions per split that
ask for a reply in the other language, such as "Answer in Persian: how large should a
touch target be?" Only the language of these replies counts.

The [workflow](../../.github/workflows/answers.yml) runs Gemma 4 12B with llama.cpp
on GitHub's machines. It runs only on request, because one split keeps twelve of them
busy for 40 minutes. The script uses whatever model `LLM_PROVIDER` points at:

```bash
python -m scripts.evaluate_answers run dev 1/1 part.json
python -m scripts.evaluate_answers merge dev dev-answers.json part.json
```

It indexes the articles for a temporary user and rolls the database back.

### Follow-up questions

[follow_ups.json](follow_ups.json) continues conversations about the same articles.
Each of its 64 entries per split names the questions that came before (`after`) and the
one it repeats in fewer words (`asks`). "And if I set it to zero?" only makes sense after
a question about parallel Pods. Of the 64,

- 48 need the conversation to be understood. About a third switch the language, and 9 or
  10 come after two turns instead of one.
- 8 also need it, but the articles have no answer.
- 8 start a new subject with a complete question. There the conversation can only get in
  the way.

Asked alone, every question behind them gets a correct reply, so an error here comes
from the conversation. The earlier turns hold the replies recorded in
[dev-answers.json](dev-answers.json) and [test-answers.json](test-answers.json).
[evaluate_follow_ups.py](../../scripts/evaluate_follow_ups.py) scores the new reply like
any other. `fact` marks follow-ups that ask for only one key fact of a longer question.

### Answer results

Gemma 4 12B answered both splits with the default settings. Every reply is in
[dev-answers.json](dev-answers.json) and [test-answers.json](test-answers.json). The
[project page](https://abolfazlrwm.github.io/docubot/#answers) shows them next to the
sources.

The [held-out questions](https://github.com/Abolfazlrwm/docubot/actions/runs/53092765410):

| | All | English | Persian |
| --- | ---: | ---: | ---: |
| Correct | 102 of 104 | 51 of 52 | 51 of 52 |
| Correct and cites the evidence | 101 of 104 | 50 of 52 | 51 of 52 |
| The passages had every key fact | 101 of 104 | 50 of 52 | 51 of 52 |
| Citations that lead to the evidence | 152 of 162 | 75 of 81 | 77 of 81 |
| No answer in the pages, and it says so | 16 of 16 | 8 of 8 | 8 of 8 |
| In the language of the question | 120 of 120 | 60 of 60 | 60 of 60 |
| In the other language when asked to | 15 of 16 | 8 of 8 | 7 of 8 |

The [dev questions](https://github.com/Abolfazlrwm/docubot/actions/runs/53088200313):

| | All | English | Persian |
| --- | ---: | ---: | ---: |
| Correct | 97 of 104 | 49 of 52 | 48 of 52 |
| Correct and cites the evidence | 97 of 104 | 49 of 52 | 48 of 52 |
| The passages had every key fact | 97 of 104 | 49 of 52 | 48 of 52 |
| Citations that lead to the evidence | 156 of 170 | 74 of 85 | 82 of 85 |
| No answer in the pages, and it says so | 16 of 16 | 8 of 8 | 8 of 8 |
| In the language of the question | 120 of 120 | 60 of 60 | 60 of 60 |
| In the other language when asked to | 15 of 16 | 7 of 8 | 8 of 8 |

On both splits, every question whose key facts were among the passages has a correct
answer. The errors that are left come from search. Three held-out replies are weaker
than the count suggests: `rollouts-04` and `rollouts-08` give the key fact but add that
the documents do not say so directly, and `maintain-05` gives the right advice only in
general terms.

### Changes to the answers

| Change | Split | Correct | And cites the evidence | Facts in the passages | Says there is no answer | Own language |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Release 1.8.0 | [dev](https://github.com/Abolfazlrwm/docubot/actions/runs/53060556366) | 85 | 75 | 92 | 16 | 112 |
| | [test](https://github.com/Abolfazlrwm/docubot/actions/runs/53060577299) | 94 | 87 | 95 | 15 | 118 |
| Ten passages, clearer prompt | [dev](https://github.com/Abolfazlrwm/docubot/actions/runs/53088200313) | 97 | 97 | 97 | 16 | 120 |
| | [test](https://github.com/Abolfazlrwm/docubot/actions/runs/53092765410) | 102 | 101 | 101 | 16 | 120 |
| The same with reranking | [dev](https://github.com/Abolfazlrwm/docubot/actions/runs/53088219729) | 96 | 96 | 97 | 16 | 119 |
| | [test](https://github.com/Abolfazlrwm/docubot/actions/runs/53099784754) | 100 | 99 | 101 | 15 | 120 |

The last two columns count 16 and 120 questions, the others 104. On test, eight
replies became correct with the new prompt and none became wrong. In the reranked test
run, `stateful-09` and `conduct-14` are right, but in words that the rules do not know.

The first dev run showed what to change:

- Five passages held the key facts for 92 questions, ten hold them for 97. Ten make a
  prompt about 700 tokens longer. The cross-encoder needs only five.
- Of the 31 English questions with a Persian passage, eight got a Persian reply. The
  prompt now ends with a rule about the language. Before the question, such a rule
  failed for [21 of the 33](https://github.com/Abolfazlrwm/docubot/actions/runs/53058503700) with three or more Persian passages.
- Ten correct replies came without a citation. The model had written `[1, 3]`, and the
  API only understood `[1]`.

The first version of that rule made the model ignore Persian questions that ask for an
English reply. The evaluation could not notice, so the language requests were added.
Of [six more wordings](https://github.com/Abolfazlrwm/docubot/actions/runs/53083862191), the current one did best: all 18 questions
that had gone wrong before got the right language, and 16 of 17 requests were followed.

All of this was worked out on dev with one model. Another one may need different words.

### Follow-up results

Every reply is in [dev-follow-ups.json](dev-follow-ups.json) and
[test-follow-ups.json](test-follow-ups.json). The
[held-out follow-ups](https://github.com/Abolfazlrwm/docubot/actions/runs/53258599285):

| | All | English | Persian |
| --- | ---: | ---: | ---: |
| Correct | 42 of 48 | 22 of 24 | 20 of 24 |
| Correct and cites the evidence | 41 of 48 | 22 of 24 | 19 of 24 |
| The passages had every key fact | 43 of 48 | 23 of 24 | 20 of 24 |
| No answer in the pages, and it says so | 7 of 8 | 4 of 4 | 3 of 4 |
| New subject, correct | 8 of 8 | 4 of 4 | 4 of 4 |
| In the language of the question | 63 of 64 | 31 of 32 | 32 of 32 |

The [dev follow-ups](https://github.com/Abolfazlrwm/docubot/actions/runs/53255550925):

| | All | English | Persian |
| --- | ---: | ---: | ---: |
| Correct | 44 of 48 | 24 of 24 | 20 of 24 |
| Correct and cites the evidence | 44 of 48 | 24 of 24 | 20 of 24 |
| The passages had every key fact | 45 of 48 | 24 of 24 | 21 of 24 |
| No answer in the pages, and it says so | 8 of 8 | 4 of 4 | 4 of 4 |
| New subject, correct | 8 of 8 | 4 of 4 | 4 of 4 |
| In the language of the question | 64 of 64 | 32 of 32 | 32 of 32 |

On test, four of the six errors come from search. `conduct-12` is right but in the wrong
language, and `rollouts-08` says what happens but not which controller does it. Two more
replies differ from the count. `conduct-14` does say that the documents give no time
limit, in words that the rules do not know. `leadership-02` counts as correct, but it
adds that the documents do not fully explain the difference.

### Changes to the follow-ups

| Version | Split | Correct | Facts in the passages | Says there is no answer | New subject | Own language |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Release 1.9.0 | [dev](https://github.com/Abolfazlrwm/docubot/actions/runs/53214609590) | 34 | 36 | 8 | 8 | 62 |
| | [test](https://github.com/Abolfazlrwm/docubot/actions/runs/53258397938) | 38 | 39 | 8 | 8 | 61 |
| Three searches, clearer rewrite | [dev](https://github.com/Abolfazlrwm/docubot/actions/runs/53255550925) | 44 | 45 | 8 | 8 | 64 |
| | [test](https://github.com/Abolfazlrwm/docubot/actions/runs/53258599285) | 42 | 43 | 7 | 8 | 63 |
| The same with reranking | [dev](https://github.com/Abolfazlrwm/docubot/actions/runs/53255572127) | 44 | 45 | 7 | 8 | 63 |
| | [test](https://github.com/Abolfazlrwm/docubot/actions/runs/53258624140) | 44 | 43 | 8 | 8 | 64 |

The first two numbers count 48 questions, the next two 8 each and the last one all 64.
On test, five follow-ups became correct and one became wrong, because the passage for
`legal-11` is no longer among the ten. The gain is smaller than on dev, where the
searches were chosen. English stays at 22 of 24, and Persian rises from 16 to 20.

Release 1.9.0 let the model rewrite a follow-up and searched only for the result. The
dev runs showed three problems:

- The model left 21 of the 56 questions that need the conversation as they were. For
  [nine of them](https://github.com/Abolfazlrwm/docubot/actions/runs/53207849450) it had
  gone on with the conversation and answered, for up to four minutes, and the reply was
  thrown away. It now gets the conversation as one text and leaves two as they were.
- Even these rewritten questions find the facts for only 40 of 48 follow-ups. The table
  below shows [what other searches add](https://github.com/Abolfazlrwm/docubot/actions/runs/53214015915).
- After Persian turns, two English questions got Persian replies. The rule about the
  language now names the earlier questions as well. Of the 17 follow-ups that switch the
  language, it answers 16 correctly, against 15 and 14 with
  [two other wordings](https://github.com/Abolfazlrwm/docubot/actions/runs/53214830805).

| Searches | Facts among ten passages | In one long document |
| --- | ---: | ---: |
| The question as typed | 33 | 33 |
| The rewritten question | 40 | 40 |
| Both, and the rewritten one in the document that the last answer cited | 45 | 40 |
| Both, and the rewritten one near the passages that the last answer cited | 45 | 45 |
| The typed one, and with the earlier questions near those passages | 43 | 43 |

In the last column, all eight articles are one document. Chat uses the fourth row, and the
last one if the rewrite fails or is turned off.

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
domain, and the questions are not user traffic. Apart from the follow-ups, all of
them are full questions or descriptions. Only the [first corpus](../corpus.json) has
exact-code lookups.
The evaluation starts with clean page text. It does not cover latency, and
extraction only through the check of Persian PDFs above. One model wrote all the
answers, and their scores say nothing about false additions to the key facts.

## Sources and license

The page text is based on:

- [Open Source Guides](https://github.com/github/opensource.guide/tree/89d10cba4fac10de4713583183bda724f4ea2ce6),
  © Open Source Guides authors
- [Kubernetes documentation](https://github.com/kubernetes/website/tree/78a6cd19166cf703ffea32d4a9920de7d3eae994),
  © The Kubernetes Authors

Both are used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
which also covers the text under `documents` and the quotes in `evidence`. It
was modified: only some sections are included, without markup, links, images,
asides, emoji or one example that names individuals. The authors do not endorse
this project. The rest of the dataset is under the [MIT license](../../LICENSE).
