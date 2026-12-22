#!/usr/bin/env python3
from __future__ import annotations

import copy
import json
import secrets
import zipfile
from pathlib import Path
from typing import Any

import piexif  # type: ignore

from sticker_convert.auth.auth_whatsapp import SWB
from sticker_convert.converter import StickerConvert
from sticker_convert.definitions import CONFIG_DIR
from sticker_convert.job_option import CompOption, CredOption, OutputOption
from sticker_convert.uploaders.upload_base import UploadBase
from sticker_convert.utils.callback import CallbackProtocol, CallbackReturn
from sticker_convert.utils.emoji import extract_emojis
from sticker_convert.utils.files.metadata_handler import MetadataHandler
from sticker_convert.utils.files.sanitize_filename import sanitize_filename
from sticker_convert.utils.media.codec_info import AUDIO_EXT, CodecInfo
from sticker_convert.utils.media.format_verify import FormatVerify
from sticker_convert.utils.translate import I

WHATSAPP_TAG = 0x5741
piexif.TAGS["0th"][WHATSAPP_TAG] = {  # type: ignore
    "name": "WhatsAppStickerMetadata",
    "type": piexif.TYPES.Undefined,
}


def insert_exif(im: Path, pack_id: str, name: str, publisher: str, emojis: list[str]):
    if im.suffix == ".webp":
        metadata_dict = {
            "sticker-pack-id": pack_id,
            "sticker-pack-name": name,
            "sticker-pack-publisher": publisher,
            "emojis": emojis,
        }
        metadata = json.dumps(metadata_dict, ensure_ascii=False).encode("utf-8")
        exif_dict: dict[str, dict[int, bytes] | None]
        try:
            exif_dict = piexif.load(str(im))  # type: ignore
        except (ValueError, piexif.InvalidImageDataError):
            exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
        ifd0_section = exif_dict["0th"]
        if ifd0_section is None:
            ifd0_section = {}
            exif_dict["0th"] = ifd0_section
        ifd0_section[WHATSAPP_TAG] = metadata
        exif_bytes = piexif.dump(exif_dict)  # type: ignore
        piexif.insert(exif_bytes, str(im))  # type: ignore
    elif im.suffix == ".png":
        from PIL import Image
        from PIL.PngImagePlugin import PngInfo

        exif = PngInfo()
        exif.add_text("sticker-pack-id", pack_id)  # type: ignore
        exif.add_text("sticker-pack-name", name)  # type: ignore
        exif.add_text("sticker-pack-publisher", publisher)  # type: ignore
        exif.add_text("emojis", json.dumps(emojis, ensure_ascii=False))  # type: ignore

        img = Image.open(im)
        img.load()  # To allow overwriting in place
        img.save(im, pnginfo=exif)


class UploadWhatsapp(UploadBase):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.base_spec.size_max_img = 100000
        self.base_spec.size_max_vid = 500000
        self.base_spec.duration_min = 8
        self.base_spec.duration_max = 10000
        self.base_spec.set_res(512)
        self.base_spec.set_format((".webp",))

        self.spec_cover = CompOption(
            size_max_img=50000,
            size_max_vid=50000,
            animated=False,
        )
        self.spec_cover.set_res(96)
        self.spec_cover.set_res(96)
        self.spec_cover.set_fps(0)
        self.spec_cover.set_format((".png",))

        self.webp_spec = copy.deepcopy(self.base_spec)
        self.webp_spec.set_format((".webp",))
        self.webp_spec.animated = None if self.opt_comp.fake_vid else True

        self.png_spec = copy.deepcopy(self.base_spec)
        self.png_spec.set_format((".png",))
        self.png_spec.animated = False

        self.opt_comp_merged = copy.deepcopy(self.opt_comp)
        self.opt_comp_merged.merge(self.base_spec)

    def upload_whatsapp(self) -> tuple[int, int, list[str]]:
        urls: list[str] = []
        title, author, emoji_dict = MetadataHandler.get_metadata(
            self.opt_output.dir,
            title=self.opt_output.title,
            author=self.opt_output.author,
        )
        if not title:
            self.cb.put(I("Title is required for compressing .wastickers"))
            return 0, 0, urls
        if not author:
            self.cb.put(I("Author is required for compressing .wastickers"))
            return 0, 0, urls
        packs = MetadataHandler.split_sticker_packs(
            self.opt_output.dir,
            title=title,
            file_per_pack=30,
            separate_image_anim=not self.opt_comp.fake_vid,
        )
        pack_ids: dict[str, str] = {}

        swb = SWB()
        stickers_ok = 0
        stickers_total = 0
        for pack_title, stickers in packs.items():
            stickers_total += len(stickers)
            out_f = Path(
                self.opt_output.dir, sanitize_filename(pack_title + ".wastickers")
            ).as_posix()
            pack_id = secrets.token_hex(32).upper()
            pack_ids[out_f] = pack_id

            MetadataHandler.set_metadata(
                self.opt_output.dir, author=author, title=title, newline=True
            )
            with zipfile.ZipFile(out_f, "w", zipfile.ZIP_DEFLATED) as zipf:
                cover_opt_comp_merged = copy.deepcopy(self.opt_comp)
                cover_opt_comp_merged.merge(self.spec_cover)

                cover_path_old = MetadataHandler.get_cover(self.opt_output.dir)
                cover_path_new = Path("bytes.png")
                if cover_path_old is None:
                    # First image in the directory, extracting first frame
                    first_image = next(
                        i
                        for i in sorted(self.opt_output.dir.iterdir())
                        if Path(self.opt_output.dir, i.name).is_file()
                        and i.suffix not in (".txt", ".wastickers") + AUDIO_EXT
                    )
                    self.cb.put(I("Creating cover using {}").format(first_image.name))
                    success, _, cover_data, _ = StickerConvert.convert(
                        Path(self.opt_output.dir, first_image),
                        cover_path_new,
                        cover_opt_comp_merged,
                        self.cb,
                        self.cb_return,
                    )
                    if not success:
                        self.cb.put(
                            I(
                                "Warning: Cannot compress cover {}, unable to create .wastickers"
                            ).format(first_image.name)
                        )
                        continue
                else:
                    if not FormatVerify.check_file(
                        cover_path_old, spec=self.spec_cover
                    ):
                        success, _, cover_data, _ = StickerConvert.convert(
                            cover_path_old,
                            cover_path_new,
                            cover_opt_comp_merged,
                            self.cb,
                            self.cb_return,
                        )
                        if not success:
                            self.cb.put(
                                I(
                                    "Warning: Cannot compress cover {}, unable to create .wastickers"
                                ).format(cover_path_old.name)
                            )
                            continue
                    else:
                        with open(cover_path_old, "rb") as f:
                            cover_data = f.read()

                assert isinstance(cover_data, bytes)
                zipf.writestr("cover.png", cover_data)
                zipf.write(Path(self.opt_output.dir, "author.txt"), "author.txt")
                zipf.write(Path(self.opt_output.dir, "title.txt"), "title.txt")

                for src in stickers:
                    if emoji_dict:
                        emojis = extract_emojis(emoji_dict.get(src.name, ""))
                    else:
                        emojis = []
                    insert_exif(src, pack_id, title, author, emojis)

                    self.cb.put(
                        I("Verifying {} for compressing into .wastickers").format(src)
                    )

                    if self.opt_comp.fake_vid or CodecInfo.is_anim(src):
                        ext = ".webp"
                    else:
                        ext = ".png"
                    dst = f"bytes{ext}"

                    if not (
                        FormatVerify.check_file(src, spec=self.webp_spec)
                        or FormatVerify.check_file(src, spec=self.png_spec)
                    ):
                        success, _, image_data, _ = StickerConvert.convert(
                            Path(src),
                            Path(dst),
                            self.opt_comp_merged,
                            self.cb,
                            self.cb_return,
                        )
                        assert isinstance(image_data, bytes)
                        if not success:
                            self.cb.put(
                                I(
                                    "Warning: Cannot compress file {}, skip this file..."
                                ).format(Path(src).name)
                            )
                            continue
                    else:
                        with open(src, "rb") as f:
                            image_data = f.read()

                    zipf.writestr(f"{src.stem}{ext}", image_data)

                    for ext in (".ogg", ".opus"):
                        audio_src = src.with_suffix(ext)
                        if audio_src.exists():
                            with open(audio_src, "rb") as f:
                                audio_data = f.read()
                            zipf.writestr(audio_src.name, audio_data)
                            break

            self.cb.put(out_f)
            urls.append(out_f)
            stickers_ok += len(stickers)

        if swb.success is False:
            self.cb.put(I("Note: WhatsApp not setup yet for uploading"))
        else:

            def wsb_upload(cmd: list[str]):
                msg = I("Uploading...")
                self.cb.put(("msg", (msg,), None))
                for r in swb.run(cmd):
                    if r is None:
                        continue
                    if r["event"] == "send":
                        self.cb.put(
                            I(
                                "Uploaded {} to WhatsApp group 'sticker-whatsapp-bridge'"
                            ).format(r["fpath"])
                        )
                    elif r["event"] == "login_success":
                        self.cb.put(I("Login WhatsApp success"))
                    elif r["event"] == "error":
                        self.cb.put(I("Error during upload: {}").format(r["message"]))
                swb.kill()

            audio_stickers = [
                i
                for i in sorted(self.opt_output.dir.iterdir())
                if (
                    i.is_file()
                    and (
                        i.with_suffix(".opus").is_file()
                        or i.with_suffix(".ogg").is_file()
                    )
                    and i.suffix not in (".opus", ".ogg")
                )
            ]

            if len(audio_stickers) > 0:
                msg = I(
                    "WhatsApp Web cannot send audio sticker inside stickerpack\n"
                    "Uploading audio sticker as individual stickers"
                )
                self.cb.put(("msg", (msg,), None))

            cmd_base = [
                "send",
                "--json",
                "--auth-info",
                str(CONFIG_DIR / "SWB/auth"),
            ]
            for out_f in urls:
                cmd = copy.deepcopy(cmd_base)
                cmd.append("-p")
                cmd.append(out_f)
                cmd.append("--pack-id")
                cmd.append(pack_ids[out_f])
                wsb_upload(cmd)
            if len(audio_stickers) > 0:
                cmd = copy.deepcopy(cmd_base)
                for audio_sticker in audio_stickers:
                    cmd.append("-p")
                    cmd.append(str(audio_sticker.resolve()))
                wsb_upload(cmd)

        return stickers_total, stickers_total, urls

    @staticmethod
    def start(
        opt_output: OutputOption,
        opt_comp: CompOption,
        opt_cred: CredOption,
        cb: CallbackProtocol,
        cb_return: CallbackReturn,
    ) -> tuple[int, int, list[str]]:
        exporter = UploadWhatsapp(opt_output, opt_comp, opt_cred, cb, cb_return)
        return exporter.upload_whatsapp()
