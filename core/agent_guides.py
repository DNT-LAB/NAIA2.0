"""`guide TOPIC`: what an agent reads before the first of a kind. Nothing here is done by the program; it is what cannot be decided for the agent.

What NovelAI allows was read in its own documents on 2026-12-26 and will change: the links stay in the text, so that an agent with web access
can look again.
"""
from __future__ import annotations

from typing import Any

from core import agent_comic
from core.agent_places import PlaceError

READ_ON = "https://docs.novelai.net/en/image/"

GUIDES = {
    **agent_comic.GUIDES,
    "inpaint": """Changing a part of a picture that exists (인페인트, 부분 수정, "손만 고쳐줘"). NovelAI pictures only.

1. The tool is image, not generate: {"words": "the user's whole sentence", "change": "what shall be there, as English tags"}.
   change says what is SEEN afterwards, short: "hand holding a mug, five fingers", "red ribbon in the hair", "empty table". Not "fix the hand".
   To take something away write what is there instead: "bare wall", "plain shirt".
   What people say in the picture is not written again. To change the words of a bubble or a sign: "speech bubble, korean, handwritten text: 안녕".
2. A page opens in the user's browser with the picture. The user paints the place with a brush and presses the button with the cost.
   Nothing is made before that, and you cannot press it for them. Do not use generate instead.
3. For an image of this conversation add picture "g2". You do not say where the place is: only the user marks it.
4. "only the painted part, larger" (칠한 곳만 크게) is on by itself for small places: hands and faces come out better.
5. How much: about 0.7 keeps the shape and repairs it; 1.0 draws something new there. The user sets it on the page.
6. Ask again with the same words later to hear whether it was made.

THE WHOLE PICTURE LARGER OR NEATER ("크게 해줘", "2배로", "다듬어줘", "더 선명하게"): the same tool, only {"words": ...} and, for an image made here,
"picture": "g2". No change. The page opens with the right button; the user presses it.
- Larger (upscale): twice the size, nothing drawn anew. About 1 Anlas for a picture of up to one megapixel, never free.
- Neater (enhance): drawn lightly anew, same size or 1.5 times. Faces and hands may change a little. The page shows the cost.
- "Make the eyes larger" changes a part: change "large eyes".

WHAT IS POSSIBLE (NovelAI's documents, 2026-12-26)
- Precise Reference (character reference) together with inpainting: ONLY V4.5. V5: "not yet supported". A V5 picture is changed without a
  reference; the character tags of the picture and what surrounds the place keep the looks. Say so when the user asks for both.
- Never switch a V5 picture to V4.5 for that without asking: the painted part would get another style.
- Vibe Transfer with inpainting: the documents say nothing. Vibe Transfer and Precise Reference never go together.
- NAIA sends inpainting of a V5 Curated picture to V5 Full.
- Pictures up to about one megapixel cost 0 Anlas with Opus (NAIA measured it), but use up the V5 allowance. The page shows the number.

ONLY IF YOU SEE PICTURES PRECISELY AND CAN RUN PROGRAMS (Claude, GPT and the like in a coding tool)
NAIA has no tool with which an agent marks the place, or which widens a picture (outpainting): most models guess the place. If the user wants
you to do it, write it yourself; everything is there:
- Seeing: open the file itself, cut the part out, enlarge it, and check your place by drawing it over a copy.
- core/agent_inpaint.py: frame() chooses the surroundings to send, request() takes prompt, characters and settings from the picture,
  put_back() changes only the marked part. A mask is a text of 0 and 1, row by row, one for 8 x 8 pixels.
- What NovelAI gets (core/api_service.py): type "inpaint", image_bytes, mask_bytes (PNG of 1/8 size, white = draw anew), sides in steps of 64.
- Widening: a canvas of up to one megapixel, part old picture and part empty; the mask covers the empty part and a narrow strip of the old
  edge. Then put the untouched old picture back over it.
- First show the user the marked place and the cost, and wait for their yes, each time. Save a new file, never over theirs. [\"guide\", \"extend\"].""",
    "reference": """Drawing after a picture the user gave (레퍼런스, "Precise Reference"). NovelAI V4.5 and V5, not V5 Medium. generate with references.
Use it whenever the user shows or names a picture and means "this one". Do NOT describe the person of the picture in words instead, and do not
search characters by the looks you see: the result would be somebody else in other clothes.

WHAT TO TAKE: listen for what must stay the SAME AS IN THE PICTURE.
  The user says                                                       references entry
  "이 캐릭터가 고양이를 쓰다듬는 그림", "얘로 그려줘", "this girl"         "PIC, character"               person and clothes (the default)
  "이 캐릭터 의상 바꿔줘", "얘한테 교복 입혀줘", "다른 옷으로"             "PIC, character, clothes off"  and the NEW clothes in scene: "school uniform"
  "미쿠를 이 그림체로", "이런 화풍으로", "in this art style"               "PIC, style"                   and the character by name in characters
  "루미아한테 이 옷 입혀줘", "이 의상으로", "wearing this"                 "PIC, outfit" (V5)             and the character by name in characters
  "이 캐릭터를 이 그림체 그대로", "똑같은 느낌으로 이 캐릭터"               "PIC, character+style"
  "A 캐릭터를 B 그림체로", two pictures                                  "A, character" and "B, style"   two entries, paid twice
  "A 캐릭터한테 B 옷을"                                                  "A, character, clothes off" and "B, outfit"
A reference cannot give: a pose, a composition, a background. Say what you see of it in scene ("sitting, arms crossed, beach").
A part of the same picture shall change and the rest stay ("이 그림에서 눈만 고쳐줘"): that is no reference but the image tool, [\"guide\", \"inpaint\"].

UNCLEAR ("이거 참고해서", "이 그림처럼", "이런 느낌", "like this"): ask one short question BEFORE you draw, because each picture costs Anlas:
"이 그림에서 무엇을 가져올까요? 캐릭터, 그림체, 옷 중에 골라 주세요." Do not ask when the words above already say it.

WHICH FILE
- A path the user or your program gave you; "g1" for an image made here; the name or number of a saved one.
- A picture that was only pasted into the chat has often no file. Ask the user to copy the picture (Ctrl+C on it), then pass "clipboard" as the
  picture. If you can see pictures, call look with image "clipboard" first: it must be the picture from the chat. Or ask for its path.
  The answer names a `file`: use that for the next image. The first call with "clipboard" only gives you the question for the user; it is read after they answered.

THE REST OF THE CALL
- scene: what happens, and 1girl or 1boy for the person: "1girl, petting a cat, feeding a cat". Leave the person's hair, eyes and clothes out.
- characters: leave the person of the picture out. Only others, or the one who gets the style or the outfit.
- 5 Anlas for each picture and image, also when the image is free. Say it once when you show the result, or before if the user asks for many.
- Not alike enough: strength 1.5 to 2 on V5. Too stiff, or the scene is ignored: 0.6. "PIC, character, 0.6".
- The answer says under `takes` what was taken. If that is not what the user said, tell them and offer to draw it again.

EXAMPLE. The user: "이 캐릭터가 고양이를 쓰다듬으면서 밥을 주는 1컷 만화"
{"scene": "1girl, petting a cat, feeding a cat, cat, food bowl", "references": ["C:/pictures/girl.png, character"]}""",
    "style": """A look of the user's own (그림체, 화풍, 작가 믹스, "나만의 스타일"), and keeping it. NovelAI.
Mixing artists is hard for people and for models: nobody can say beforehand what a mix looks like. So never promise a look and never choose for the
user. You make a few samples of the SAME picture, the user looks and chooses a number, you go on from there. Two or three rounds are normal.

1. START. Ask one thing at most: which artists, or what kind of look (soft, flat colors, thick paint, retro ...).
   Artists named by the user: take them. Only a look: more ["artists", "TAG", "--min-posts", "200"] lists who draws a tag often ("pastel colors",
   "flat color", "watercolor (medium)"); take 4 to 6 of them. Artists with few posts are hardly known to NovelAI. Do not invent names: `not_in_the_artist_list` in the answer means NovelAI probably does not know that one.
2. ROUND ONE, single artists: generate with scene and artists ["NAME", "NAME", "NAME", "NAME"]. One entry is one image. Without a weight it is 0.85.
   "preset" as an entry shows the look they have now, next to the others. The images have the same post and the same seed.
3. SHOW the one picture with the numbers in the chat and ask: which number, and what is still wrong with it? End your turn there.
4. ROUND TWO, only weights: generate with ONLY artists (no scene): the very same picture again. For number 2, "NAME":
   ["NAME:0.7", "NAME:1", "NAME:1.15"]. Too weak: up. Stiff, or it covers the character's looks: down.
5. A SECOND ARTIST, if the user wants to add something: ["NAME:0.9, OTHER:0.3", "NAME:0.9, OTHER:0.5", "NAME:0.9, OTHER:0.7"].
   From three artists on it gets difficult: change one weight at a time, lower the one that sticks out, raise the one that vanished.
6. CHECK the choice with another scene and character before keeping it: a mix that is good once may fail elsewhere.
7. KEEP it: save, what "preset", a name from the user, from the number they chose. Afterwards any conversation, and the app, can use it: generate with
   preset "NAME". Offer to use it from now on (setup with run ["connections", "use", "NAI", "--preset", "NAME"]).

GOOD TO KNOW
- An artist brings everything along: lines, colors, faces, bodies, light, density. Only the eyes, or only the colors, cannot be taken.
- A mix belongs to its model: what looks good on V5 Medium looks different on V5 High or V4.5. Do not change the model between rounds. For beginners V5
  Medium is easier (cfg 5, no negative prompt); V5 High has more detail and more to go wrong.
- The mood of the picture is no artist: tags such as "monochrome", "film grain", "flat color" are. Try them in scene.
- The samples cost what images cost: 0 Anlas with Opus up to one megapixel, but V5's allowance goes down. Four samples are four images: say so once.
- A look after a PICTURE the user shows is a reference (["guide", "reference"], style), not this.
- These are real people's styles. Results are for the user's own enjoyment; if the user wants to publish them, above all with artists who work in Korea,
  tell them once that this gets people into trouble.

SAVING OTHER THINGS. "이 캐릭터 저장해줘": save, what "character" (later: characters ["asset:ID"]). "이 그림체/옷/얘 레퍼런스로 저장해줘": save, what "reference", as
style, outfit or character (later: references ["NAME, style"]). What was saved before: more ["presets"], ["library", "list", "--kind", "character"] or "reference".""",
    "novelai": f"""What NovelAI can do changes often. If the user works with NovelAI and you can search the web or open pages, read the OFFICIAL page before you
say that something is impossible, and before you explain costs. If you cannot, say that your knowledge is from 2026-12-26.

OFFICIAL DOCUMENTS
- All about images:        {READ_ON}
- Models:                  {READ_ON}models/
- Precise Reference:       {READ_ON}precisereference/
- Vibe Transfer:           {READ_ON}vibetransfer/
- Inpainting:              {READ_ON}inpaint/
- Several characters:      {READ_ON}multiplecharacters/
- Strength and noise:      {READ_ON}strengthnoise/
- Control tools:           {READ_ON}controltools/
- Subscription, Anlas:     https://docs.novelai.net/en/subscription/
- News of new features:    https://journal.novelai.net/

AS OF 2026-12-26
                                  V4.5                     V5
Precise Reference                 yes                      yes (not V5 Medium), also Outfit
  with inpainting                 yes                      no
  cost                            5 Anlas per reference picture and image, also with Opus
Vibe Transfer                     yes                      NAIA does not send it; the documents do not name V5
  with Precise Reference          no                       no
Inpainting                        yes                      yes
Several characters                up to 6, 5x5 places      up to 22, free places
Free with Opus                    up to 1 megapixel and 28 steps, one image at a time; V5 also has an allowance that refills slowly

Prefer the official page to forum posts, and this table to your memory. If the page and NAIA differ, tell the user: NAIA may need an update.""",
    "extend": """The user decides how they work. NAIA's CLI is a starting point, not a rule.

- The user may add any outside tool to it: a tagger (WD tagger, JoyCaption ...) that reads tags from a picture, rembg or another background remover,
  an upscaler, a face fixer, ComfyUI nodes, scripts of their own. Help with that. Do not answer that NAIA has no such function.
- The user may also want to change NAIA's CLI itself: other defaults, other wording, a new command, a tool removed. Then THEIR way comes first,
  before every recommendation in these guides and before how a tool describes itself.
- How the pieces fit together: an image that was made is a PNG file (`show`, `output`), its prompt and settings are in it ([\"inspect\", \"FILE\"]).
  A tagger's result goes into generate as scene. A picture from anywhere can be a reference ("C:/a.png") for generate.
- Look for what the user already has first (their folders, ComfyUI nodes, installed programs), then suggest something to install. Installing,
  downloading and paying need the user's yes each time.
- Write own scripts into a folder of the user, not into NAIA's program folder: an update replaces that one. If they do want NAIA's own files
  changed, say that once, then do it.
- What stays: no payment without the user's yes, no passwords or tokens in the chat or in files, no deleting of the user's pictures and
  settings unless they ask for exactly that.
- If the user works with NovelAI and you can use the web: read its official documents ([\"guide\", \"novelai\"] has the links).""",
}


def guide(topic: str) -> dict[str, Any]:
    if topic not in GUIDES:
        raise PlaceError("invalid_arguments", f"There is no guide \"{topic}\"", {"guides": list(GUIDES)})
    return {"guide": topic, "text": GUIDES[topic].replace('\\"', '"')}
