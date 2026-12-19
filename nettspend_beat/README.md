# Beat w klimacie Nettspenda + sample z głosu

Generator w Pythonie, który robi oryginalny beat w stylu underground/plugg/rage
(szklane dzwonki, rozmyty pad, przesterowane 808, rolle hi-hatów) wokół sampla
z nagranego głosu. Wszystkie instrumenty są syntetyzowane w kodzie, bez
gotowych sampli.

- **Tempo:** 150 BPM (half-time)
- **Tonacja:** D-moll, Dm7 → B♭maj7 → Fmaj7 → Am7
- **Długość:** 44 takty, ok. 1:10

## Co się dzieje z głosem

1. Odszumianie (spectral gating, profil szumu brany z przerwy między frazami).
2. Cięcie na 6 chopów (sylab) przyciąganych do minimów energii.
3. Hard autotune vocoderem WORLD (`pyworld`):
   - chopy śpiewają melodię hooka (A4–C5–F4…), z lekkim podbiciem formantów,
   - całe frazy zamieniają się w melodię: kontur mowy jest rozciągnięty
     i skwantowany do pentatoniki D-moll.
4. Sampler: stuttery 1/32 z rosnącą wysokością, „demon" chopy o kwintę w dół,
   reverse swelle przed dropami, zwolnione frazy w bridge'u.

## Aranżacja

| Takty | Sekcja | Co gra |
|---|---|---|
| 1–4 | intro | pad + dzwonki z otwierającym się filtrem, fraza z autotune, riser |
| 5–12 | hook | pełne bębny, 808, melodia z chopów |
| 13–20 | zwrotka | bębny z 16-kami, rimy, mniej melodii, miejsce na rap |
| 21–28 | hook 2 | hook + gwizdany lead |
| 29–32 | bridge | bez bębnów, zwolnione frazy, werbel-roll |
| 33–40 | hook 3 | wszystko + dubel wokalu oktawę niżej |
| 41–44 | outro | filtr się zamyka, tape stop |

## Uruchomienie

```bash
pip install -r requirements.txt   # potrzebny też ffmpeg
python make_beat.py input/voice.mp3
```

Pliki wynikowe w `output/`:

- `nettspend_type_beat_150bpm_Dmin.wav` / `.mp3`: pełny beat (−9 LUFS, peak −1 dBFS)
- `nettspend_type_beat_150bpm_Dmin_bez_wokalu.mp3`: wersja bez chopów
- `vocal_sample_loop_150bpm_Dmin.wav`: 4-taktowa pętla z chopów (bez szwu na pętli)
- `vocal_sample_autotune_Dmin.wav`: obie frazy zamienione w melodię
- `stems/*.flac`: drums, 808, melody, vocals, fx (24-bit)
- `chops/*.wav`: one-shoty (raw i nastrojone na D4) do własnego samplera

Pliki audio i nagranie głosu są w `.gitignore`, bo repo jest publiczne.
