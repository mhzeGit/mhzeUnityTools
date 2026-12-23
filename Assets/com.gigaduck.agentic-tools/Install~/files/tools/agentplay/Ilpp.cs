// Ilpp <in.dll> <out.dll> <Unity's own response file for this step> <Managed folder of the build> <BuiltinILPPs folder> <build copy>
// Runs the IL post-processors on a DLL that Unity runs over it in a player build, without Unity: swapped code then has everything Unity adds
// after the compiler (such as the registration of Burst jobs). Built and run by agentplay_copy.py; the interface of Unity 6000.7 and newer.
using System; using System.Collections.Generic; using System.IO; using System.Linq; using System.Runtime.Loader; using System.Text.RegularExpressions;
using Mono.Cecil; using Mono.Cecil.Cil; using Unity.CompilationPipeline.Common.ILPostProcessing;

static class Ilpp
{
    static int Main(string[] a)
    {
        string dir = a[4];
        AssemblyLoadContext.Default.Resolving += (c, n) => { string p = Path.Combine(dir, n.Name + ".dll"); return File.Exists(p) ? c.LoadFromAssemblyPath(p) : null; };
        return Run(a, dir);
    }

    sealed class Resolver : DefaultAssemblyResolver
    {
        readonly Dictionary<string, string> _at = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase); readonly Dictionary<string, AssemblyDefinition> _have = new Dictionary<string, AssemblyDefinition>();
        public Resolver(IEnumerable<string> refs) { foreach (string r in refs) _at.TryAdd(Path.GetFileNameWithoutExtension(r), r); }
        public override AssemblyDefinition Resolve(AssemblyNameReference n, ReaderParameters p)
        {
            if (_have.TryGetValue(n.Name, out var d)) return d;
            return _at.TryGetValue(n.Name, out string f) ? _have[n.Name] = AssemblyDefinition.ReadAssembly(f, new ReaderParameters { AssemblyResolver = this, InMemory = true }) : null;
        }
        public override AssemblyDefinition Resolve(AssemblyNameReference n) => Resolve(n, new ReaderParameters());
        public void Self(AssemblyDefinition d) => _have[d.Name.Name] = d;
    }

    static int Run(string[] a, string dir)
    {
        // Unity's line: "pipe" p "in.dll" "out folder" "DEFINE"... "reference.dll"...
        var words = Regex.Matches(File.ReadAllText(a[2]), "\"([^\"]*)\"").Select(m => m.Groups[1].Value).Skip(3).ToList();
        var refs = words.Where(w => w.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)).Select(r => Regex.IsMatch(r, @"^Library[\\/]Bee[\\/]") ? Path.Combine(a[3], Path.GetFileName(r).Replace(".ref.dll", ".dll")) : Path.IsPathRooted(r) ? r : Path.Combine(a[5], r)).Distinct().ToList();
        var defs = words.Where(w => !w.Contains('/') && !w.Contains('\\') && !w.EndsWith(".dll")).ToList();
        var missing = refs.Where(r => !File.Exists(r)).ToList(); if (missing.Count > 0) { Console.WriteLine("missing references: " + string.Join(", ", missing.Take(5))); return 3; }
        var resolver = new Resolver(refs); bool pdb = File.Exists(Path.ChangeExtension(a[0], ".pdb"));
        var asm = AssemblyDefinition.ReadAssembly(a[0], new ReaderParameters { AssemblyResolver = resolver, InMemory = true, ReadSymbols = pdb, SymbolReaderProvider = pdb ? new PortablePdbReaderProvider() : null }); resolver.Self(asm);
        int ran = 0, changed = 0; bool bad = false; string who = "";
        var ctx = new MonoCecilPostProcessorContext(asm, resolver, refs, defs, new Dictionary<string, string>(), (level, text, file, line, column) => { Console.WriteLine(who + " " + level + ": " + text); bad |= level.ToString().Contains("Error"); });
        foreach (string p in Directory.GetFiles(dir, "*.CodeGen.dll").OrderBy(x => x, StringComparer.Ordinal))
            foreach (Type t in AssemblyLoadContext.Default.LoadFromAssemblyPath(p).GetTypes().Where(t => typeof(IMonoCecilILPostProcessor).IsAssignableFrom(t) && !t.IsAbstract))
            {
                var inst = (IMonoCecilILPostProcessor)Activator.CreateInstance(t, true); who = t.Name;
                if (!inst.ShouldRun(asm.Name.Name, refs, defs)) { Console.WriteLine(who + ": not needed"); continue; }
                var r = inst.Run(ctx); ran++; Console.WriteLine(who + ": " + r); if (r.ToString() != "NoChange" && r.ToString() != "Unmodified") changed++;
            }
        if (ran == 0) { Console.WriteLine("no post-processor ran"); return 2; }
        ctx.Assembly.Write(a[1], new WriterParameters { WriteSymbols = pdb, SymbolWriterProvider = pdb ? new PortablePdbWriterProvider() : null, DeterministicMvid = true });
        return bad ? 1 : 0;
    }
}
