#!/bin/bash
# 双引擎管理总控菜单

show_menu() {
    clear
    echo "=========================================="
    echo "  vLLM + SGLang 双引擎管理系统"
    echo "=========================================="
    echo ""
    echo "📦 1. 一键部署（自动化）"
    echo "   - 在服务器上自动安装并启动两个引擎"
    echo "   - 命令: bash auto_deploy_dual_engine.sh"
    echo ""
    echo "🔧 2. CC Switch 插件"
    echo "   - 在 CC Switch 中添加两个 provider"
    echo "   - 命令: python3 setup_ccswitch_dual_engine.py"
    echo ""
    echo "📊 3. 实时监控"
    echo "   - 显示两个引擎的状态、延迟、GPU 使用率"
    echo "   - 命令: python3 monitor_dual_engine.py"
    echo ""
    echo "🧪 4. 性能对比测试"
    echo "   - 对比 vLLM 和 SGLang 的性能"
    echo "   - 命令: python3 benchmark_vllm_vs_sglang.py"
    echo ""
    echo "🔄 5. 快速切换引擎"
    echo "   - 切换到 vLLM:   python3 setup_ccswitch_dual_engine.py vllm"
    echo "   - 切换到 SGLang: python3 setup_ccswitch_dual_engine.py sglang"
    echo ""
    echo "📄 6. 查看日志"
    echo "   - vLLM:   ssh root@73.237.141.115 'tail -f ~/vllm.log'"
    echo "   - SGLang: ssh root@73.237.141.115 'tail -f ~/sglang.log'"
    echo ""
    echo "❓ 7. 帮助文档"
    echo "   - 显示详细使用说明"
    echo ""
    echo "🚪 0. 退出"
    echo ""
    echo "=========================================="
}

while true; do
    show_menu
    read -p "请选择 (0-7): " choice
    
    case $choice in
        1)
            echo ""
            echo "开始一键部署..."
            echo "这会在 73.237.141.115 上自动安装并启动两个引擎"
            read -p "确认继续? (y/n): " confirm
            if [[ "$confirm" == "y" || "$confirm" == "Y" ]]; then
                bash ~/.qclaw/workspace/scripts/auto_deploy_dual_engine.sh
            fi
            read -p "按 Enter 继续..."
            ;;
        2)
            echo ""
            echo "设置 CC Switch 插件..."
            python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py
            read -p "按 Enter 继续..."
            ;;
        3)
            echo ""
            echo "启动实时监控..."
            echo "按 Ctrl+C 退出监控"
            sleep 2
            python3 ~/.qclaw/workspace/scripts/monitor_dual_engine.py --interval 5
            ;;
        4)
            echo ""
            echo "运行性能对比测试..."
            python3 ~/.qclaw/workspace/scripts/benchmark_vllm_vs_sglang.py
            read -p "按 Enter 继续..."
            ;;
        5)
            echo ""
            echo "快速切换引擎"
            echo "  1) vLLM"
            echo "  2) SGLang"
            read -p "选择 (1 或 2): " engine_choice
            if [[ "$engine_choice" == "1" ]]; then
                python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py vllm
            elif [[ "$engine_choice" == "2" ]]; then
                python3 ~/.qclaw/workspace/scripts/setup_ccswitch_dual_engine.py sglang
            else
                echo "无效选择"
            fi
            read -p "按 Enter 继续..."
            ;;
        6)
            echo ""
            echo "选择查看的日志:"
            echo "  1) vLLM 日志"
            echo "  2) SGLang 日志"
            read -p "选择 (1 或 2): " log_choice
            if [[ "$log_choice" == "1" ]]; then
                ssh root@73.237.141.115 "tail -f ~/vllm.log"
            elif [[ "$log_choice" == "2" ]]; then
                ssh root@73.237.141.115 "tail -f ~/sglang.log"
            fi
            ;;
        7)
            echo ""
            echo "=========================================="
            echo "  帮助文档"
            echo "=========================================="
            echo ""
            echo "📖 快速开始:"
            echo "  1. 首次使用: 运行 '一键部署' (选项 1)"
            echo "  2. 设置 CC Switch: 运行 'CC Switch 插件' (选项 2)"
            echo "  3. 启动监控: 运行 '实时监控' (选项 3)"
            echo "  4. 在 Codex 中测试"
            echo ""
            echo "📖 日常使用:"
            echo "  - 监控状态: 运行 '实时监控' (选项 3)"
            echo "  - 切换引擎: 运行 '快速切换' (选项 5)"
            echo "  - 对比性能: 运行 '性能对比' (选项 4)"
            echo ""
            echo "📖 故障排除:"
            echo "  - 引擎离线: 查看日志 (选项 6)"
            echo "  - 重新部署: 运行 '一键部署' (选项 1)"
            echo "  - 手动启动: ssh 到服务器运行 bash ~/start_vllm.sh"
            echo ""
            read -p "按 Enter 继续..."
            ;;
        0)
            echo "退出"
            exit 0
            ;;
        *)
            echo "无效选择"
            sleep 1
            ;;
    esac
done
