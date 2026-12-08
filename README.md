# PixelFX

Boîtier d'effets DJ fait maison, inspiré du Pioneer RMX, qui pilote les effets de Serato DJ Pro en MIDI. Il se pose à côté d'un Pioneer DDJ-1000SRT et tourne entièrement sur un Raspberry Pi 5.

- 6 faders pour la profondeur des effets
- 8 boutons lumineux : 6 ON FX, 2 LOOP
- 2 encodeurs à poussoir : taille de boucle, nombre de temps des FX
- un écran 7 pouces (affichage en cours de développement)
- un boîtier en PLA imprimé, avec une plaque de dessus en aluminium 5052 de 1,6 mm

Le Pi envoie le MIDI au Mac par le réseau (RTP-MIDI), donc aucun câble USB vers l'ordinateur.

## Contenu du dépôt

| Dossier | Contenu |
| --- | --- |
| `code/` | Script des commandes (`pixelfx_controls.py`), service systemd, script d'installation |
| `hardware/impression-3d/` | Pièces du boîtier v8 en STL |
| `hardware/impression-3d/outils/` | Gabarits de montage (fenêtre de l'écran, pliage de l'alu) |
| `hardware/decoupe-alu/` | Plaque de dessus et joues en DXF, prêts pour SendCutSend (5052, 1,6 mm) |
| `docs/` | Schéma de câblage des faders |

## Matériel

| Composant | Qté | Rôle |
| --- | --- | --- |
| Raspberry Pi 5 | 1 | Cerveau, MIDI réseau, écran |
| MCP3008 | 1 | Convertisseur 10 bits en SPI, lit les faders |
| Fader linéaire B10K | 6 | Profondeur des effets |
| MCP23017 (module) | 1 | Extension I2C (0x20) : boutons sur le port A, LED sur le port B |
| ULN2803A | 1 | Commute les LED 12 V des boutons |
| Bouton à LED 19 mm | 8 | ON FX ×6, LOOP ×2 |
| Encodeur EC11 à poussoir | 2 | Boucle et temps des FX |
| Écran 7 pouces HDMI tactile | 1 | Affichage |

Visserie : M3 tête fraisée partout (M3 × 16 avec écrous pour le boîtier), M2.5 d'origine pour le Pi.

## Câblage

![Câblage des faders vers le MCP3008 et le Pi](docs/cablage_faders_mcp3008.png)

Alimentations sur la breadboard : 3,3 V pour les faders et les puces, 12 V pour les LED des boutons (via l'ULN2803A), 5 V à part. Masses communes. Rien d'autre que du 3,3 V sur les broches du Pi.

| Élément | Broches du Pi |
| --- | --- |
| MCP3008 (SPI0) | SCLK GPIO11, MISO GPIO9, MOSI GPIO10, CE0 GPIO8 |
| MCP23017 (I2C1) | SDA GPIO2, SCL GPIO3 |
| Encodeur gauche | A GPIO5, B GPIO6, poussoir GPIO13 |
| Encodeur droit | A GPIO25, B GPIO26, poussoir GPIO27 |

Faders vus de dessous : broche 1 = curseur (vers CH0 à CH5), broche 2 = +3,3 V, broche X = masse. Un fader qui monte à l'envers : inverser ses fils 1 et 2, ou `FADER_INVERT = True`.

## Messages MIDI (canal 1)

| Commande | Message |
| --- | --- |
| Faders FX1-1 à FX2-3 | CC 20 à 25 |
| Boutons ON FX | Notes 36 à 41 |
| Boutons LOOP deck 1 / 2 | Notes 42 / 43 |
| Encodeur gauche : tourner, enfoncé + tourner, clic | Notes 50-51, 52-53, 54 |
| Encodeur droit : tourner, enfoncé + tourner, clic | Notes 60-61, 62-63, 64 |

À associer une fois dans le mapping MIDI de Serato.

## Installation

Sur le Pi (Raspberry Pi OS 64 bits) :

1. `sudo raspi-config` : activer SPI et I2C, puis redémarrer.
2. Installer [rtpmidid](https://github.com/davidmoreno/rtpmidid) (paquet .deb des releases), puis `sudo systemctl enable --now rtpmidid`.
3. Dans `code/` : `./install.sh`. Le script crée `~/pixelfx` avec son venv et installe le service `pixelfx`.
4. Vérifier : `i2cdetect -y 1` affiche `20`, `aconnect -l` montre le port PixelFX relié à rtpmidid.

Sur le Mac : Configuration audio et MIDI, fenêtre Réseau, se connecter au Pi.

## Impression

PLA, imprimé sur Bambu Lab X2D. La cale des faders (2,5 mm) rapproche les faders de la façade. Les trous des boutons sont à repercer à 26 mm pour que l'écrou serre sur l'aluminium seul.

## Licence

[MIT](LICENSE)
