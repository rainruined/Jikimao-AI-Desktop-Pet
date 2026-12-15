import { t } from "../i18n";
import React from "react";
import type { PetSettings } from "../types/pet";

type Props = {
  settings: PetSettings;
  onUpdateSettings: (next: PetSettings) => void;
};

export function MusicDanceSettings({ settings, onUpdateSettings }: Props) {
  return (
    <div className="panel-card">
      <label className="toggle-row">
        <span>{t("播放音乐时跳舞")}</span>
        <input type="checkbox" aria-describedby="music-dance-detail" checked={settings.musicDance}
          onChange={(event) => onUpdateSettings({ ...settings, musicDance: event.target.checked })} />
      </label>
      <div className="skin-desc" id="music-dance-detail">
        {t("用支持的本机音乐播放器放歌，她空闲时约每 9～14 秒跳一次。仅限有舞蹈动作的外观。网页、视频和陪看不会触发。这个功能不用麦克风，也不截屏。")}
      </div>
    </div>
  );
}
