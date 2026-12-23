// FitDll <old.dll> <new.dll> <old stored.json> <new stored.json> <out.dll> <folder with Mono.Cecil.dll> <Managed folder of the player>
// Makes a TEST version of new game code that can read the data of an older build: scenes and assets in a build are plain bytes in the order of
// the stored fields, so code with other stored fields reads them wrongly and the player crashes. In every type whose stored fields differ, new
// ones become unstored (they keep the default from the code), gone ones are put back (unused), and all get the old order.
// The two lists come from "DllCheck stored", the only place that knows which fields Unity stores. Built and run by agentplay_fit.py.
using System; using System.Collections.Generic; using System.IO; using System.Linq; using System.Runtime.Loader; using System.Text.Json;
using Mono.Cecil;

static class FitDll
{
    static int Main(string[] a)
    {
        AssemblyLoadContext.Default.Resolving += (c, n) => { string p = Path.Combine(a[5], n.Name + ".dll"); return File.Exists(p) ? c.LoadFromAssemblyPath(p) : null; };
        return Run(a);
    }

    static ModuleDefinition _old, _new;
    static readonly Dictionary<string, TypeReference> Copies = new Dictionary<string, TypeReference>();
    static readonly string[] StoredBy = { "UnityEngine.SerializeField", "UnityEngine.SerializeReference" };

    static Dictionary<string, List<(string name, string text)>> Read(string path) => JsonDocument.Parse(File.ReadAllText(path)).RootElement.EnumerateObject()
        .ToDictionary(t => t.Name, t => t.Value.EnumerateArray().Select(f => (f[0].GetString(), f[1].GetString())).ToList());

    static TypeDefinition Find(ModuleDefinition m, string name) => m.GetType(name.Replace('+', '/'));

    static int Run(string[] a)
    {
        var libraries = new DefaultAssemblyResolver(); libraries.AddSearchDirectory(a[6]); // enum values in attributes: the writer has to know their size
        _old = ModuleDefinition.ReadModule(new MemoryStream(File.ReadAllBytes(a[0])), new ReaderParameters { AssemblyResolver = libraries }); _new = ModuleDefinition.ReadModule(new MemoryStream(File.ReadAllBytes(a[1])), new ReaderParameters { AssemblyResolver = libraries });
        var before = Read(a[2]); var now = Read(a[3]);
        foreach (string name in before.Keys.Where(now.ContainsKey).Where(t => !before[t].SequenceEqual(now[t])).OrderBy(t => t, StringComparer.Ordinal))
        {
            var type = Find(_new, name); var was = Find(_old, name);
            if (type == null || was == null) { Console.Error.WriteLine("type not found: " + name); return 1; }
            var unused = now[name].ToList(); var order = new List<FieldDefinition>(); var back = new List<string>();
            foreach (var f in before[name])
            {
                int at = unused.IndexOf(f);
                if (at >= 0) { order.Add(type.Fields.First(x => x.Name == f.name && Stored(x))); unused.RemoveAt(at); }
                else { order.Add(PutBack(was.Fields.First(x => x.Name == f.name && Stored(x)))); back.Add(f.name); }
            }
            foreach (var f in unused) Unstore(type.Fields.First(x => x.Name == f.name && Stored(x)));
            foreach (var f in order) type.Fields.Remove(f);
            foreach (var f in order) type.Fields.Add(f);
            Console.WriteLine(name + "\t" + string.Join(",", unused.Select(f => f.name)) + "\t" + string.Join(",", back));
        }
        _new.Write(a[4]);
        return 0;
    }

    static bool Stored(FieldDefinition f) => !f.IsStatic && (f.CustomAttributes.Any(x => StoredBy.Contains(x.AttributeType.FullName)) || (f.IsPublic && !f.IsNotSerialized && !f.IsInitOnly));

    static void Unstore(FieldDefinition f)
    {
        f.IsNotSerialized = true;
        foreach (var x in f.CustomAttributes.Where(x => StoredBy.Contains(x.AttributeType.FullName)).ToList()) f.CustomAttributes.Remove(x);
    }

    static FieldDefinition PutBack(FieldDefinition was)
    {
        var f = new FieldDefinition(was.Name, was.Attributes & ~(FieldAttributes.HasDefault | FieldAttributes.HasFieldMarshal | FieldAttributes.HasFieldRVA), Map(was.FieldType));
        foreach (var x in was.CustomAttributes.Where(x => StoredBy.Contains(x.AttributeType.FullName))) f.CustomAttributes.Add(new CustomAttribute(_new.ImportReference(x.Constructor)));
        return f;
    }

    // The old code's type, seen from the new code. A type that is gone there comes back as a bare copy that holds only its stored fields.
    static TypeReference Map(TypeReference t)
    {
        if (t is ArrayType array) return new ArrayType(Map(array.ElementType), array.Rank);
        if (t is GenericInstanceType g) { var made = new GenericInstanceType(Map(g.ElementType)); foreach (var x in g.GenericArguments) made.GenericArguments.Add(Map(x)); return made; }
        if (!(t is TypeDefinition d)) { if (t is TypeSpecification || t.IsGenericParameter) throw new NotSupportedException("a stored field of type " + t.FullName); return _new.ImportReference(t); }
        var same = Find(_new, d.FullName);
        if (same != null) return same;
        if (Copies.TryGetValue(d.FullName, out var copy)) return copy;
        if (Chain(d).Any(b => b.FullName == "UnityEngine.Object")) { var b = d.BaseType; while (b is TypeDefinition own && Find(_new, own.FullName) == null) b = own.BaseType; return Map(b); } // stored as a link, whatever its class
        if (d.HasGenericParameters) throw new NotSupportedException("the generic type " + d.FullName + " is gone");
        var back = new TypeDefinition(d.IsNested ? "" : d.Namespace, d.Name + (d.IsNested ? "_WasNested" : ""), (d.Attributes & ~TypeAttributes.VisibilityMask) | TypeAttributes.Public, d.BaseType == null ? null : Map(d.BaseType));
        Copies[d.FullName] = back; _new.Types.Add(back);
        foreach (var f in d.Fields.Where(f => d.IsEnum || Stored(f)))
        {
            var field = new FieldDefinition(f.Name, f.Attributes, f.FieldType == d ? back : Map(f.FieldType)) { Constant = f.HasConstant ? f.Constant : null };
            if (!f.HasConstant) field.HasConstant = false;
            foreach (var x in f.CustomAttributes.Where(x => StoredBy.Contains(x.AttributeType.FullName))) field.CustomAttributes.Add(new CustomAttribute(_new.ImportReference(x.Constructor)));
            back.Fields.Add(field);
        }
        return back;
    }

    static IEnumerable<TypeReference> Chain(TypeDefinition d)
    {
        for (TypeReference b = d.BaseType; b != null; b = (b as TypeDefinition)?.BaseType)
        {
            yield return b;
            if (!(b is TypeDefinition) && (b.Namespace == "UnityEngine" || b.Namespace.StartsWith("UnityEngine."))) { if (b.Name == "MonoBehaviour" || b.Name == "ScriptableObject" || b.Name == "Behaviour" || b.Name == "Component") yield return new TypeReference("UnityEngine", "Object", _old, null); }
        }
    }
}
