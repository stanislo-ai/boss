# Headbop

Animacja headbop z jednego obrazka, w rytm muzyki.

    ./fetch_models.sh                      # raz na sesję
    python3 headbop.py projects/<nazwa>/config.json

Config: `pivot` (punkt obrotu na szyi), `head_poly` (widoczna głowa), `head_poly_ext` (głowa + część pod kołnierzem),
`front_color*` (kołnierz rysowany nad głową), `crop` [x, y, bok] w obrazie z dodanym `pad_top`,
`rot_deg` (6), `squash` (0.03), `title_lines`, `intro_end`. `DEBUG_C=0,1` zapisuje klatki kontrolne do `work/`.

## Several characters in one image

`python3 headbop_group.py projects/<name>/config.json` (add `debug` to only dump stills to `work/`).
Every character has its own pivot, tilt direction (`rot` > 0 is the viewer's left), collar and patches under the head.
`view` picks the output frame and `extend_bg` can point to a project script that paints scenery outside the source image
(see `projects/yuta`). `tools/upscale_anime.py` makes the 2x source. `fonts/mangat.ttf` is supplied by the user and is not in git.
