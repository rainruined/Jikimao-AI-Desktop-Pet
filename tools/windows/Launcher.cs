using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Windows.Forms;

[assembly: AssemblyTitle("极其猫")]
[assembly: AssemblyProduct("极其猫")]
[assembly: AssemblyVersion("0.3.8.0")]
[assembly: AssemblyFileVersion("0.3.8.0")]

static class PetLauncher
{
    // Match Electron's preferences even if its files are missing. Read them
    // only on a startup failure, without loading any additional assemblies.
    static string Language(string home)
    {
        try
        {
            var prefs = new FileInfo(Path.Combine(home, ".runtime", "profile", "ui-prefs.json"));
            if (prefs.Exists && prefs.Length <= 65536)
            {
                var match = Regex.Match(File.ReadAllText(prefs.FullName),
                    @"""uiLanguage""\s*:\s*""(zh|en|ja|ko)""");
                if (match.Success) return match.Groups[1].Value;
            }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        try
        {
            var marker = new FileInfo(Path.Combine(home, "tools", "ui-language.txt"));
            if (marker.Exists && marker.Length <= 32)
            {
                string value = File.ReadAllText(marker.FullName).Trim();
                if (value == "zh" || value == "en" || value == "ja" || value == "ko") return value;
            }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return CultureInfo.CurrentUICulture.TwoLetterISOLanguageName;
    }

    static int Explain(string zh, string en, string ja, string ko)
    {
        string title = "Gemini-chan", message = en;
        switch (Language(AppDomain.CurrentDomain.BaseDirectory))
        {
            case "zh": title = "极其猫"; message = zh; break;
            case "ja": title = "とてもねこ"; message = ja; break;
            case "ko": message = ko; break;
        }
        MessageBox.Show(message, title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
        return 1;
    }

    [STAThread]
    static int Main()
    {
        try
        {
            string home = AppDomain.CurrentDomain.BaseDirectory;
            string client = Path.Combine(home, "client");
            string desktop = Path.Combine(client, "electron.exe");
            if (!File.Exists(desktop) || !File.Exists(Path.Combine(home, "python", "python.exe"))
                || !File.Exists(Path.Combine(home, "tools", "serve.py")))
                return Explain(
                    "找不到极其猫的程序文件。请从完整的安装目录启动，或用原安装包安装到新的空文件夹。",
                    "Some files are missing. Start Gemini-chan from the complete install folder or reinstall it in a new, empty folder.",
                    "必要なファイルが見つかりません。インストール先のフォルダーから起動するか、元のインストーラーで別の空のフォルダーに入れ直してください。",
                    "필요한 파일이 없습니다. 설치 파일이 모두 있는 폴더에서 실행하거나 원본 설치 프로그램으로 새 빈 폴더에 다시 설치하세요.");
            string temp = Path.Combine(home, ".runtime", "temp");
            Directory.CreateDirectory(temp);
            var start = new ProcessStartInfo
            {
                WorkingDirectory = client, FileName = desktop,
                Arguments = "--disable-background-networking", UseShellExecute = false,
            };
            foreach (string key in new[] { "ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "ELECTRON_NO_ASAR",
                "ELECTRON_ENABLE_LOGGING", "VITE_DEV_SERVER_URL", "PET_LAUNCHER_CONFIG" })
                start.EnvironmentVariables.Remove(key);
            foreach (string key in new[] { "TEMP", "TMP", "TMPDIR" }) start.EnvironmentVariables[key] = temp;
            using (Process child = Process.Start(start))
                return child == null ? Explain(
                    "无法启动极其猫。请确认安装目录中的文件完整。",
                    "Gemini-chan could not start. Check that all files are present in the install folder.",
                    "とてもねこを起動できません。インストール先のファイルがすべて揃っているか確認してください。",
                    "Gemini-chan을 시작할 수 없습니다. 설치 폴더에 필요한 파일이 모두 있는지 확인하세요.") : 0;
        }
        catch (UnauthorizedAccessException)
        {
            return Explain(
                "极其猫无法访问安装目录。请关闭程序，把完整目录移到你能写入的本地文件夹，再打开极其猫.exe。",
                "Gemini-chan cannot access the install folder. Close the app, move the entire folder to a writable location on this PC, then open 极其猫.exe.",
                "インストール先にアクセスできません。アプリを閉じ、書き込み可能な場所にフォルダーごと移動してから「极其猫.exe」を開いてください。",
                "설치 폴더에 접근할 수 없습니다. 앱을 닫고 폴더 전체를 이 PC에서 쓰기 가능한 위치로 옮긴 다음 ‘极其猫.exe’를 실행하세요.");
        }
        catch
        {
            return Explain(
                "启动失败。请确认安装文件夹可写、磁盘有剩余空间，再打开极其猫.exe。",
                "Startup failed. Check disk space and write access to the install folder, then open 极其猫.exe again.",
                "起動できませんでした。空き容量とインストール先への書き込み権限を確認してから「极其猫.exe」をもう一度開いてください。",
                "실행하지 못했습니다. 디스크 여유 공간과 설치 폴더 쓰기 권한을 확인한 다음 ‘极其猫.exe’를 다시 실행하세요.");
        }
    }
}
