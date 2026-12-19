"""修复 MainForm.cs 因编码往返损坏的中文文本（按行号整行替换，从后往前应用）。"""
import io

PATH = r"ui\BlogSyncUI\MainForm.cs"

REPAIRS = {
    11: '    public string Status = "待执行";',
    84: "        // UI 从工作台预览面板启动时，默认会落在 WorkBuddy 主窗口后面，",
    85: "        // 看起来像被「遮盖」。启动时强制置顶一次再还原，保证窗口可见。\n"
        "        Shown += (_, _) => { TopMost = true; TopMost = false; Activate(); };",
    97: '            SetRunStatus("初始化失败", UiTheme.DangerSoft, UiTheme.Danger);',
    98: '            MessageBox.Show(this, "初始化失败: " + ex.Message, "BlogSync", MessageBoxButtons.OK, MessageBoxIcon.Error);',
    104: "        // WinForms 停靠按 z-order 逆序计算：后添加的 Dock 控件先占用边缘。\n"
         "        // 必须先加 Fill 容器，再加 Left 侧栏；顶栏同理必须在内容区之后添加。\n"
         "        // 否则内容区会从窗口 x=0 开始布局，被侧栏盖住左半部分。\n"
         "        var content = new Panel { Dock = DockStyle.Fill, BackColor = UiTheme.Surface };",
    143: "        // 导航放在一个 Dock=Top 的容器里，避免与底部页脚争抢停靠空间。\n"
         "        var navHost = new Panel { Dock = DockStyle.Top, Height = 48 * 4 + 16, BackColor = Color.Transparent };",
    211: "    /// <summary>顶栏右侧：状态标记靠右，使用指南在其左侧，整体垂直居中。</summary>",
    240: '            1 => "集中管理运行参数、路径与大模型增强",',
    241: '            2 => "查看每篇文章在每个平台的发布状态",',
    242: '            _ => "按运行记录检索日志，快速定位问题"',
    248: "        // TableLayoutPanel 单元格里的自定义 Panel 必须 Dock=Fill，\n"
         "        // 否则会保持默认小尺寸，卡片挤成窄条、内部控件被压缩。\n"
         "        var card = new RoundedPanel { Dock = DockStyle.Fill };",
    268: "    /// <summary>卡片头部右侧操作区：从右往左依次摆放，按钮垂直居中。</summary>",
    343: "        // 输入框统一包一层描边外壳，避免白底白框「漂浮」在卡片上。\n"
         "        if (input is ModernTextBox textBox)",
    433: '        countPill.Set("0 篇", UiTheme.AccentSoft, UiTheme.Accent);',
    444: '        _queueGrid.Columns.Add("Status", "状态");',
    456: '                : s.Contains("执行中") ? UiTheme.Accent : UiTheme.Muted;',
    462: '            Hint = "粘贴博客园文章地址，点「加入队列」开始",',
    490: '        string[] names = { "知乎", "51CTO", "简书", "阿里云" };',
    552: '        _startBtn = new ModernButton("开始同步", ButtonKind.Primary) { Dock = DockStyle.Fill, Margin = new Padding(0, 6, 8, 4) };',
    589: "        // 关键：布局容器必须挂到页面上；之前漏掉这行导致同步页只有底部进度条、正文全空。\n"
         "        page.Controls.Add(layout);",
    639: '        AddField(runGrid, 0, 0, "平台（逗号分隔）", _platformsTxt);',
    642: '        AddField(runGrid, 1, 1, "等待登录（秒）", _loginTxt);',
    648: '        var pathCard = Card("路径与账本", "相对路径自动基于项目根目录解析");',
    654: '        AddField(pathGrid, 0, 0, "状态账本", _stateTxt);',
    668: '        AddField(aiGrid, 0, 1, "Key 环境变量名", _keyEnvTxt);',
    675: '        AddField(aiGrid, 2, 0, "请求超时（秒）", _llmTimeoutTxt);',
    676: '        AddField(aiGrid, 2, 1, "标题上限（字）", _titleMaxTxt);',
    678: '        AddField(aiGrid, 3, 0, "摘要上限（字）", _abstractMaxTxt);',
    688: '            try { LoadConfig(); _configMsg.Text = "已重新载入配置"; _configMsg.ForeColor = UiTheme.Success; }',
    691: '        var saveBtn = new ModernButton("校验并保存", ButtonKind.Primary) { Location = new Point(120, 6), Size = new Size(130, 34) };',
    697: '            Text = "API Key 只从环境变量读取，不写入配置文件。保存前自动备份 config.yaml。",',
    712: '        _statPublished = StatCard(stats, 0, "已发布 / 草稿", "0", UiTheme.Success);',
    713: '        _statFailed = StatCard(stats, 1, "失败 / 待处理", "0", UiTheme.Danger);',
    725: '            Text = "选中一行后加入队列；执行时会自动启用强制重发",',
    728: '        var card = Card("发布记录", "按最近运行时间排序，状态颜色即时可辨");',
    736: '        _stateGrid.Columns.Add("status", "状态");',
    739: '        _stateGrid.Columns.Add("last", "最后运行");',
    781: '        var leftCard = Card("运行记录", "每次同步生成一个独立目录");',
    817: '        var logCard = Card("日志内容", "报告与平台日志合并展示，可按平台筛选");',
    847: "    /// 清除从 WorkBuddy 沙箱继承到子进程的环境变量。\n"
         "    /// PYTHONPATH 指向 safe-delete shim，会让 Python 文件操作走 broker 并抛 WinError 5；\n"
         "    /// CODEBUDDY_* 也会改变 playwright 浏览器启动行为。同步 Harness 自身管理文件，\n"
         "    /// 无需任何沙箱注入，故全部剔除，让子进程获得与普通终端一致的文件权限。\n"
         "    /// </summary>",
    945: '            "5. 大模型 Key 通过环境变量设置，配置页不会保存密钥明文。",',
    952: '        if (urls.Count == 0) { MessageBox.Show(this, "请粘贴至少一个以 http 开头的博客园文章 URL。", "BlogSync"); return; }',
    973: '        _queueCount.Set($"{_jobs.Count} 篇", UiTheme.AccentSoft, UiTheme.Accent);',
    1023: '        if (!_jobs.Any(j => j.Status == "待执行" || j.Status == "失败"))',
    1025: '            MessageBox.Show(this, "队列中没有待执行的任务。", "BlogSync");',
    1048: '        SetRunStatus(_running ? "正在执行…" : "就绪",',
    1055: '        var pending = _jobs.Where(j => j.Status == "待执行" || j.Status == "失败").ToList();',
    1059: '            if (ct.IsCancellationRequested) { SetJobStatus(job, "已取消"); break; }',
    1060: '            SetJobStatus(job, "执行中");',
    1063: '            if (!ok && ct.IsCancellationRequested) SetJobStatus(job, "已取消");',
    1141: '        AppendLive("[用户取消] 已终止当前任务");',
    1142: '        SetRunStatus("已取消", UiTheme.WarnSoft, UiTheme.Warn);',
    1216: '            _configMsg.Text = "保存成功。备份: " + (string.IsNullOrEmpty(backup) ? "（原文件不存在）" : backup);',
    1275: '            _logView.Text = string.IsNullOrEmpty(content) ? "（无匹配日志）" : content;',
}

with io.open(PATH, encoding="utf-8") as f:
    lines = f.read().split("\n")

for no in sorted(REPAIRS, reverse=True):
    lines[no - 1] = REPAIRS[no]

text = "\n".join(lines)
rest = [i for i, l in enumerate(lines, 1) if "\ufffd" in l]
if rest:
    print("REMAINING:", rest)
else:
    with io.open(PATH, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
    print("repaired", len(REPAIRS), "lines")
