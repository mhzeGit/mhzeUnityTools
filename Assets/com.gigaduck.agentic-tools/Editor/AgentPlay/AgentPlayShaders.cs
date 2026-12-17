using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor.Build;
using UnityEditor.Build.Reporting;
using UnityEditor.Rendering;
using UnityEngine;
using UnityEngine.Rendering;

namespace Gigaduck.AgenticTools.AgentPlay
{
    /// <summary>
    /// Shader variant report for the agent player build. With <c>AGENTPLAY_SHADER_REPORT</c> set to a file path it reports
    /// how many variants each shader, pass and keyword would compile and drops them all, a dry run that compiles nothing.
    /// Otherwise it keeps every variant: since Unity 6000.7 a player draws nothing for a material whose exact variant is
    /// missing (no nearest-variant fallback), so any variant stripped beyond the render pipeline's own stripping can make
    /// whole scenes invisible. Changes no asset. Editor only.
    /// </summary>
    public sealed class AgentPlayShaders : IPreprocessShaders, IPostprocessBuildWithReport
    {
        private static readonly Dictionary<string, Dictionary<string, int>> Keywords = new Dictionary<string, Dictionary<string, int>>();
        private static readonly Dictionary<string, int> Totals = new Dictionary<string, int>();

        public int callbackOrder => int.MaxValue; // after the render pipeline's own stripping

        private static string ReportPath => Environment.GetEnvironmentVariable("AGENTPLAY_SHADER_REPORT");

        public void OnProcessShader(Shader shader, ShaderSnippetData snippet, IList<ShaderCompilerData> data)
        {
            if (string.IsNullOrEmpty(ReportPath)) return;

            string key = shader.name + " | " + snippet.passName + " | " + snippet.shaderType;
            Totals[key] = (Totals.TryGetValue(key, out int total) ? total : 0) + data.Count;
            if (!Keywords.TryGetValue(key, out Dictionary<string, int> counts)) Keywords[key] = counts = new Dictionary<string, int>();
            foreach (ShaderCompilerData variant in data)
                foreach (ShaderKeyword keyword in variant.shaderKeywordSet.GetShaderKeywords())
                {
                    string name = keyword.name;
                    counts[name] = (counts.TryGetValue(name, out int n) ? n : 0) + 1;
                }

            data.Clear();
        }

        public void OnPostprocessBuild(BuildReport report)
        {
            if (string.IsNullOrEmpty(ReportPath)) return;

            var text = new StringBuilder();
            text.AppendLine("total variants: " + Totals.Values.Sum());
            foreach (KeyValuePair<string, int> pass in Totals.OrderByDescending(p => p.Value).Take(40))
            {
                text.AppendLine();
                text.AppendLine(pass.Value + "  " + pass.Key);
                foreach (KeyValuePair<string, int> keyword in Keywords[pass.Key].OrderByDescending(k => k.Value))
                    text.AppendLine("    " + keyword.Value + "  " + keyword.Key);
            }

            File.WriteAllText(ReportPath, text.ToString());
        }
    }
}
