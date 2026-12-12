#!/usr/bin/env python3
from __future__ import annotations

import os
import zipfile
from pathlib import Path
from typing import Any

from sticker_convert.auth.auth_whatsapp import SWB
from sticker_convert.definitions import CONFIG_DIR
from sticker_convert.downloaders.download_base import DownloadBase
from sticker_convert.job_option import CredOption, InputOption
from sticker_convert.utils.callback import CallbackProtocol, CallbackReturn
from sticker_convert.utils.translate import I


class DownloadWhatsapp(DownloadBase):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    def download_stickers_whatsapp(self) -> tuple[int, int]:
        swb = SWB()
        if swb.success is False:
            self.cb.put(("msg_block", (swb.msg,), None))
            return 0, 0
        cmds = [
            "recv",
            "--json",
            "--no-write-meta",
            "--dest",
            str(self.out_dir),
            "--auth-info",
            str(CONFIG_DIR / "SWB/auth"),
        ]

        self.cb.put(("msg_dynamic", (I("Logging in WhatsApp, please wait..."),), None))
        prompt = I(
            "Please send stickers to WhatsApp group 'sticker-whatsapp-bridge'; When done, press OK"
        )

        logged_in = False
        prompt_showing = False
        count = 0
        sticker_name_dict: dict[str, str] = {}
        for r in swb.run(cmds):
            if logged_in is True:
                if prompt_showing is False:
                    self.cb.put(("msg_block", (prompt,), None))
                    prompt_showing = True
                if self.cb_return.response_event.is_set():
                    break
            if r is None:
                continue
            if r["event"] == "recv":
                if r["type"] == "pack":
                    zip_path = self.out_dir / r["fname"]
                    with zipfile.ZipFile(zip_path, "r") as zip_f:
                        info = zip_f.getinfo(r["metadata"]["trayIconFileName"])
                        info.filename = (
                            "cover" + Path(r["metadata"]["trayIconFileName"]).suffix
                        )
                        zip_f.extract(info, path=self.out_dir)
                        self.cb.put(
                            (
                                "msg",
                                (I("Downloaded {}").format(info.filename),),
                                None,
                            )
                        )

                        for i in r["metadata"]["stickers"]:
                            info = zip_f.getinfo(i["fileName"])
                            info.filename = (
                                str(count).zfill(3) + Path(i["fileName"]).suffix
                            )
                            zip_f.extract(info, path=self.out_dir)
                            self.cb.put(
                                (
                                    "msg",
                                    (I("Downloaded {}").format(info.filename),),
                                    None,
                                )
                            )

                            audio_f = i.get("audio", {}).get("fileName")
                            if audio_f:
                                info = zip_f.getinfo(audio_f)
                                info.filename = (
                                    str(count).zfill(3) + Path(audio_f).suffix
                                )
                                zip_f.extract(info, path=self.out_dir)
                                self.cb.put(
                                    (
                                        "msg",
                                        (I("Downloaded {}").format(info.filename),),
                                        None,
                                    )
                                )
                            count += 1
                    os.remove(zip_path)

                    if (self.out_dir / "title.txt").exists():
                        self.cb.put("Warning: Overwriting title.txt")
                    pack_name = r["metadata"]["name"]
                    if pack_name:
                        with open(self.out_dir / "title.txt", "w+") as f:
                            f.write(pack_name)

                    if (self.out_dir / "author.txt").exists():
                        self.cb.put("Warning: Overwriting author.txt")
                    pack_publisher = r["metadata"]["publisher"]
                    if pack_publisher:
                        with open(self.out_dir / "author.txt", "w+") as f:
                            f.write(pack_publisher)

                elif r["type"] in ("sticker", "audio"):
                    out_f_name_orig = str(Path(r["fname"]).stem)
                    out_f_path_orig = self.out_dir / r["fname"]

                    if out_f_name_orig in sticker_name_dict:
                        out_f_name = sticker_name_dict[out_f_name_orig]
                    else:
                        out_f_name = str(count).zfill(3)
                        sticker_name_dict[out_f_name_orig] = out_f_name

                    out_f_path = (self.out_dir / out_f_name).with_suffix(r["ext"])
                    os.rename(out_f_path_orig, out_f_path)

                    self.cb.put(("msg", (I("Downloaded {}").format(r["fname"]),), None))
                    if r["type"] == "sticker":
                        count += 1
                else:
                    continue

            elif r["event"] == "login_success":
                logged_in = True
                self.cb.put(("msg_dynamic", (None,), None))
            elif r["event"] == "error":
                self.cb.put(I("Failed to download: {}").format(r["message"]))
        self.cb.put(("msg_dynamic", (None,), None))
        swb.kill()

        return count, count

    @staticmethod
    def start(
        opt_input: InputOption,
        opt_cred: CredOption | None,
        cb: CallbackProtocol,
        cb_return: CallbackReturn,
    ) -> tuple[int, int]:
        downloader = DownloadWhatsapp(opt_input, opt_cred, cb, cb_return)
        return downloader.download_stickers_whatsapp()
