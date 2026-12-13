# Headbop

Animacja headbop z jednego obrazka, w rytm muzyki.

    ./fetch_models.sh                      # raz na sesję
    python3 headbop.py projects/<nazwa>/config.json

Config: `pivot` (punkt obrotu na szyi), `head_poly` (widoczna głowa), `head_poly_ext` (głowa + część pod kołnierzem),
`front_color*` (kołnierz rysowany nad głową), `crop` [x, y, bok] w obrazie z dodanym `pad_top`,
`rot_deg` (6), `squash` (0.03), `title_lines`, `intro_end`. `DEBUG_C=0,1` zapisuje klatki kontrolne do `work/`.
