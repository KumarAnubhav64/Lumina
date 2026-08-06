# Does Lumina Actually Help an ADHD Person?

*A research-grounded audit of every ADHD-facing feature, with citations.*

This document asks one honest question: **for someone with ADHD, is what Lumina
does supported by the research literature — or is it vibes?** It maps each
feature to the peer-reviewed evidence, gives a verdict (supported / mixed /
unsupported / unstudied), and names what the literature says is missing.

**The one-sentence verdict first:** Lumina is best understood as an
**external scaffolding / self-management tool** — and the mechanisms it uses
(externalized memory, self-monitoring, task decomposition, cue-triggered
action, notification restraint) are the *same mechanisms* that have real
evidence in adult-ADHD behavioral treatment. What it is **not** is a
treatment: no app in its category has blinded RCT evidence, and claiming
otherwise would be dishonest (Sonuga-Barke et al., 2013; Păsărelu et al., 2020).

---

## 1. The evidence base Lumina leans on (the real findings)

| Finding | Source | What it says |
| --- | --- | --- |
| ADHD is an executive-function disorder: working memory, self-regulation, time | Barkley (1997), *Psychological Bulletin* | Behavioral inhibition is the core deficit; it cascades into working memory, emotion regulation, and "behavior by future consequences" — exactly the systems a scaffolding tool must compensate for |
| Working-memory deficits are large and robust | Martinussen et al. (2005), *JAACAP*; Kasper et al. (2012), *Clinical Psychology Review* | Spatial WM deficits d ≈ 0.85–1.06. Externalizing information (write it down, don't hold it in your head) is the standard compensation |
| Time perception and temporal foresight are impaired | Noreika, Falter & Rubia (2013), *Neuroscience & Biobehavioral Reviews* | Timing deficits span milliseconds → minutes → delay discounting. External clocks, "now" status, and countdowns compensate |
| Future rewards are discounted more steeply in ADHD | Jackson & MacKillop (2016), *Biol Psychiatry CNNI* | d = 0.43. "The class you can skip today" beats "the degree you want in 2028" — consequences must be made immediate and concrete |
| If-then plans ("when X, I do Y") strongly improve goal pursuit | Gollwitzer (1999), *American Psychologist*; Gollwitzer & Sheeran (2006) meta-analysis | d = 0.65 across 94 tests. Cue-linked action beats willpower — the core of gap nudges |
| CBT for adult ADHD works — via exactly these skills | Knouse, Teller & Brooks (2017), *JCCP*; Safren et al. (2005), *Behaviour Research & Therapy* | CBT components with evidence: **organizational skills, task chunking, self-monitoring, distractibility management**. Large pre–post effects (g ≈ 1.00) |
| Task chunking + tiny first steps reduce initiation barriers | Safren et al. (2005); Zeigarnik (1927), *Psychologische Forschung* | Breaking tasks down is a named CBT-ADHD skill; unfinished tasks create tension that drives completion once *started* — momentum, not motivation |
| Activity first, motivation later | Jacobson, Martell & Dimidjian (2001), *Clinical Psychology* | Behavioral activation: act according to goals; don't wait to feel like it |
| Notifications cost attention and increase strain | Ohly & Bastin (2023), *Journal of Occupational Health* | Disabling notifications improved task performance in a field experiment (N = 247). Fewer, well-timed prompts beat a noisy bot |
| Choice architecture nudges work, modestly | Thaler & Sunstein (2008); Mertens et al. (2022), *PNAS* | d ≈ 0.43 uncorrected, attenuates under publication-bias corrections. A pre-ranked "here's the best command" reduces decision load |
| Gamification: positive but context-dependent | Hamari, Koivisto & Sarsa (2014), *HICSS* | Effects depend on the user and context; long-term retention under-evaluated — don't over-invest in game layers |

## 2. The honest caveats every ADHD app must face

Three findings should temper *any* claim that Lumina (or any app) "helps ADHD":

1. **Blinded-evidence problem (Sonuga-Barke et al., 2013).** When ADHD
   outcomes are rated by people closest to the intervention (often unblinded),
   behavioral and psychological treatments look effective. When "best
   probably blinded" ratings are used, the effects **largely disappear** —
   only dietary supplements/food-color exclusion survived. Consequence:
   Lumina should claim to support **functioning and strategy use**, not to
   reduce core ADHD symptoms, and should never be presented as a treatment.
2. **Apps are unproven (Păsărelu, Andersson & Dobrean, 2020).** A systematic
   review of 109 commercial ADHD apps found *none* with published efficacy
   evidence, and near-zero overlap between what's on the app stores and what's
   in the research literature. Lumina is in good company — and equally
   unproven as a product claim.
3. **Digital interventions for ADHD specifically: weak evidence (Powell,
   Parker & Harpin, 2018; Hollis et al., 2017).** Tech-based self-management
   for ADHD shows "emerging potential" but studies are small, unblinded, and
   short. The strongest digital-intervention evidence is for anxiety and
   depression, not ADHD.

**What this means for the project:** the *mechanisms* (externalizing memory,
self-monitoring, chunking, cue-triggered prompts, notification restraint) are
evidence-aligned because they are the components of proven adult-ADHD CBT. The
*product as a whole* has no clinical study — and shouldn't pretend otherwise.

## 3. Feature-by-feature verdict

| Feature | Mechanism it uses | Evidence | Verdict |
| --- | --- | --- | --- |
| **One-tap attendance logging** | Self-monitoring, minimal friction | Self-monitoring is a core CBT-ADHD component (Knouse et al., 2017; Safren et al., 2005) | ✅ Supported mechanism |
| **Recovery-cliff `/report`** | Makes a delayed consequence immediate & concrete | Steeper delay discounting (Jackson & MacKillop, 2016); temporal foresight deficits (Noreika et al., 2013). The specific "cliff" math is Lumina's own — untested but directionally right | ✅ Supported direction, metric unstudied |
| **Nudge discipline** (≤2/day, never after 21:00, `/silent`) | Notification restraint | Interruptions cost performance/strain (Ohly & Bastin, 2023) | ✅ Strongly supported — Lumina's most evidence-aligned feature |
| **Gap nudges + "Start now"** | Cue-triggered action (external if-then) | Implementation intentions, d = 0.65 (Gollwitzer & Sheeran, 2006). Caveat: **self-generated** if-then plans beat bot-delivered prompts — see §5.1 | ✅ Supported mechanism, one caveat |
| **Daily goals + negotiation** (floors, scaling, "missed ≠ failure") | Realistic goal-setting, graded effort, no shame spiral | Organizational/goal skills are CBT-ADHD components (Safren et al., 2005); behavioral activation (Jacobson et al., 2001) | ✅ Supported mechanism |
| **`/inspire` — 5-minute steps** | Task chunking + tiny first step | Named CBT-ADHD skill (Safren et al., 2005); Zeigarnik effect (1927); initiation deficit (Barkley, 1997) | ✅ Supported mechanism, best feature fit |
| **Brain (`/idea`, folders, `/docs`, `/vault`)** | Externalized working memory | WM deficits d ≈ 0.85–1.06 (Martinussen et al., 2005; Kasper et al., 2012). "Capture now, organize later" reduces load at the moment of capture | ✅ Supported compensation; PKM itself is general, not ADHD-trial-tested |
| **`/recommend`** | Choice architecture, reduced decision load | Nudges d ≈ 0.43 (Mertens et al., 2022). Watch the autonomy/dependency risk (§5.4) | 🟡 Mixed-to-supported; dependency risk |
| **`/ask`, `/why`** | Psychoeducation/insight | Part of CBT packages, weak on its own | 🟡 Supporting, not load-bearing |
| **TIMEZONE wall clock, `/status` "now", countdowns** | External time anchors | Timing deficits (Noreika et al., 2013) | ✅ Supported compensation |
| **Gamification layer** (checkmarks, "nice") | Immediate reward | Minimal; keep it minimal — long-term gamification effects are unproven (Hamari et al., 2014) | ✅ Fine as-is; don't add more |

## 4. What the literature says is missing (next steps, in priority order)

1. **Self-generated implementation intentions.** When the bot nudges a gap, it
   should first ask the user to state their own if-then ("When I get back from
   class, I will…"). Self-formulated plans are the strong effect (Gollwitzer &
   Sheeran, 2006); a bot-supplied prompt is a weaker cousin. This is the
   single biggest evidence-based upgrade available.
2. **Distractibility management.** "Got distracted / back on track" is a named
   CBT-ADHD module (Safren et al., 2005) and completely absent from Lumina.
3. **Immediate visible progress.** Delay-discounting research says wins must
   be immediate and visible (Jackson & MacKillop, 2016). The ✅ Done buttons
   and `/docs` export do this; a small "win log" would do it more.
4. **Autonomy guardrails on `/recommend`.** Frame suggestions as options, and
   the bot already "never acts" (§17.4) — that is exactly right. Keep it.
5. **Honest framing.** A one-line "I'm a scaffolding tool, not a treatment —
   talk to a professional" in the docs/product, per the blinded-evidence and
   app-evidence findings (§2).
6. **Energy/time-of-day awareness** (already on the roadmap) — aligns with
   the self-regulation-of-arousal leg of Barkley's model.

## 5. The bottom line

**Does Lumina help an ADHD person?** Based on the literature:

- **Yes, in mechanism.** Everything Lumina does is a translation of the
  components that have actual evidence in adult-ADHD CBT: externalize memory,
  self-monitor with one tap, chunk tasks into startable steps, link action to
  cues, and **restrain the notifications**.
- **No, in treatment-claim.** No blinded trial supports any app in this
  category (Sonuga-Barke et al., 2013; Păsărelu et al., 2020; Powell et al.,
  2018). The honest framing is a *compensation scaffold that practices
  evidence-based skills*, not a fix for ADHD.
- **The riskiest feature is the most popular one to add:** gamification and
  streaks. Evidence is weakest there and shame spirals are real. Lumina's
  negotiation-first, streak-free design is the right instinct — keep it.

---

## References (verified)

- Barkley, R. A. (1997). Behavioral inhibition, sustained attention, and executive functions: Constructing a unifying theory of ADHD. *Psychological Bulletin*, 121(1), 65–94. https://doi.org/10.1037/0033-2909.121.1.65
- Gollwitzer, P. M. (1999). Implementation intentions: Strong effects of simple plans. *American Psychologist*, 54(7), 493–503. https://doi.org/10.1037/0003-066X.54.7.493
- Gollwitzer, P. M., & Sheeran, P. (2006). Implementation intentions and goal achievement: A meta-analysis of effects and processes. *Advances in Experimental Social Psychology*, 38, 69–119. https://doi.org/10.1016/S0065-2601(06)38002-1
- Hamari, J., Koivisto, J., & Sarsa, H. (2014). Does gamification work? A literature review of empirical studies on gamification. *Proceedings of the 47th Hawaii International Conference on System Sciences*, 3025–3034. https://doi.org/10.1109/HICSS.2014.377
- Hollis, C., et al. (2017). Annual Research Review: Digital health interventions for children and young people with mental health problems — a systematic and meta-review. *Journal of Child Psychology and Psychiatry*, 58(4), 474–503. https://doi.org/10.1111/jcpp.12663
- Jackson, J. N. S., & MacKillop, J. (2016). Attention-deficit/hyperactivity disorder and monetary delay discounting: A meta-analysis of case-control studies. *Biological Psychiatry: Cognitive Neuroscience and Neuroimaging*, 1(4), 316–325. https://doi.org/10.1016/j.bpsc.2016.03.007
- Jacobson, N. S., Martell, C. R., & Dimidjian, S. (2001). Behavioral activation treatment for depression: Returning to contextual roots. *Clinical Psychology: Science and Practice*, 8(3), 255–270. https://doi.org/10.1093/clipsy.8.3.255
- Kasper, L. J., Alderson, R. M., & Hudec, K. L. (2012). Moderators of working memory deficits in children with ADHD: A meta-analytic review. *Clinical Psychology Review*, 32(7), 605–617. https://doi.org/10.1016/j.cpr.2012.07.001
- Knouse, L. E., Teller, J., & Brooks, M. A. (2017). Meta-analysis of cognitive-behavioral treatments for adult ADHD. *Journal of Consulting and Clinical Psychology*, 85(7), 737–750. https://doi.org/10.1037/ccp0000216
- Martinussen, R., Hayden, J., Hogg-Johnson, S., & Tannock, R. (2005). A meta-analysis of working memory impairments in children with ADHD. *Journal of the American Academy of Child & Adolescent Psychiatry*, 44(4), 377–384. https://doi.org/10.1097/01.chi.0000153228.72591.73
- Mertens, S., Herberz, M., Hahnel, U. J. J., & Brosch, T. (2022). The effectiveness of nudging: A meta-analysis of choice architecture interventions across behavioral domains. *PNAS*, 119(31), e2107346118. https://doi.org/10.1073/pnas.2107346118
- Noreika, V., Falter, C. M., & Rubia, K. (2013). Timing deficits in attention-deficit/hyperactivity disorder (ADHD): Evidence from neurocognitive and neuroimaging studies. *Neuroscience & Biobehavioral Reviews*, 37(3), 339–366. https://doi.org/10.1016/j.neubiorev.2012.11.002
- Ohly, S., & Bastin, L. (2023). Effects of task interruptions caused by notifications from communication applications on strain and performance. *Journal of Occupational Health*, 65(1), e12408. https://doi.org/10.1002/1348-9585.12408
- Păsărelu, C. R., Andersson, G., & Dobrean, A. (2020). Attention-deficit/hyperactivity disorder mobile apps: A systematic review. *International Journal of Medical Informatics*, 138, 104133. https://doi.org/10.1016/j.ijmedinf.2020.104133
- Powell, L., Parker, J., & Harpin, V. (2018). What is the level of evidence for the use of currently available technologies in facilitating the self-management of difficulties associated with ADHD in children and young people? A systematic review. *European Child & Adolescent Psychiatry*, 27(11), 1391–1412 (Epub 2017). https://doi.org/10.1007/s00787-017-1092-x
- Safren, S. A., Otto, M. W., Sprich, S., Winett, C. L., Wilens, T. E., & Biederman, J. (2005). Cognitive-behavioral therapy for ADHD in medication-treated adults with continued symptoms. *Behaviour Research and Therapy*, 43(7), 831–842. https://doi.org/10.1016/j.brat.2004.07.001
- Sonuga-Barke, E. J. S., et al. (2013). Nonpharmacological interventions for ADHD: Systematic review and meta-analyses of randomized controlled trials of dietary and psychological treatments. *American Journal of Psychiatry*, 170(3), 275–289. https://doi.org/10.1176/appi.ajp.2012.12070991
- Thaler, R. H., & Sunstein, C. R. (2008). *Nudge: Improving decisions about health, wealth, and happiness*. Yale University Press.
- Zeigarnik, B. (1927). Über das Behalten von erledigten und unerledigten Handlungen. *Psychologische Forschung*, 9(1), 1–85. https://doi.org/10.1007/BF02409755
