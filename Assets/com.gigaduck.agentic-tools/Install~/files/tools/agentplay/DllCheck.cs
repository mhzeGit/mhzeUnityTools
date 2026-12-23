// DllCheck: may changed game code run inside an already built player? Built and run by agentplay_copy.py with the .NET SDK
// bundled with Unity. It compares two builds of one assembly by content (names instead of table numbers).
//
//   DllCheck <old.dll> <new.dll> [Managed folder of the build]   prints one JSON object. Everything a full build stores OUTSIDE the
//   assembly must be the same, or the swapped code would silently run beside old data or old native code:
//     layout       types whose stored fields changed: scenes and prefabs in the build were written with the old ones
//     defaults     stored fields whose default value changed: objects saved before the field existed got the old one baked in
//     added        new Unity object types (no MonoScript in the build: fine when code creates them, not when data refers to them)
//     removed      Unity object types and [Serializable] types that are gone: data in the build may still name them
//     editorHooks  OnValidate, serialization callbacks, [ExecuteAlways] start code: they run while Unity builds and shape its data
//     burst        code compiled to native code by Burst, or used by it: the build holds the old native code
//     order        [DefaultExecutionOrder] changed or new: the order is stored in the build
//     missing      libraries, types or members the build does not hold (it may have been stripped)
//     runtimeInit  the [RuntimeInitializeOnLoadMethod] methods, for RuntimeInitializeOnLoads.json; runtimeInitChanged
//   DllCheck stored <a.dll>          {"type": [["stored field", "what it is"], ...]} in the order Unity stores them, for FitDll
//   DllCheck same <a.dll> <b.dll>    SAME or DIFFERENT with the first differences; exit 0 or 1
using System;
using System.Collections.Generic;
using System.Collections.Immutable;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using System.Reflection.Metadata;
using System.Reflection.Metadata.Ecma335;
using System.Reflection.PortableExecutable;
using System.Text;

/// One type, field or method: what it is (Text) and which others of the same assembly it uses.
sealed class Node
{
    public string Text;
    public readonly HashSet<string> Uses = new HashSet<string>();
}

sealed class Dll : ISignatureTypeProvider<string, object>
{
    const string BurstAttribute = "Unity.Burst.BurstCompileAttribute";
    static readonly Dictionary<ushort, OpCode> Ops = typeof(OpCodes).GetFields(BindingFlags.Public | BindingFlags.Static)
        .Select(f => (OpCode)f.GetValue(null)).ToDictionary(o => (ushort)o.Value);

    public readonly MetadataReader M;
    readonly PEReader _pe;
    public readonly Dictionary<string, Lazy<Node>> All = new Dictionary<string, Lazy<Node>>();
    public readonly Dictionary<string, TypeDefinitionHandle> Types = new Dictionary<string, TypeDefinitionHandle>();
    readonly Dictionary<string, List<string>> _named = new Dictionary<string, List<string>>(); // "Type::member" -> all overloads
    readonly Dictionary<string, HashSet<string>> _arguments = new Dictionary<string, HashSet<string>>(); // generic type -> local types it is made with
    HashSet<string> _uses = new HashSet<string>();
    List<TypeReferenceHandle> _outside; // collects references while a signature is read

    public Dll(string path)
    {
        _pe = new PEReader(new MemoryStream(File.ReadAllBytes(path)));
        M = _pe.GetMetadataReader();
        foreach (var h in M.TypeDefinitions)
        {
            var t = M.GetTypeDefinition(h);
            string n = Def(h);
            Types[n] = h;
            Add("type " + n, () => TypeText(h));
            foreach (var fh in t.GetFields()) { var f = fh; Add("field " + Name(f), () => FieldText(f)); Alias(n, M.GetString(M.GetFieldDefinition(f).Name), "field " + Name(f)); }
            foreach (var mh in t.GetMethods()) { var d = mh; Add("method " + Name(d), () => MethodText(d)); Alias(n, M.GetString(M.GetMethodDefinition(d).Name), "method " + Name(d)); }
        }
        Add("assembly attributes", () => Attributes(M.GetAssemblyDefinition().GetCustomAttributes()));
    }

    void Add(string key, Func<string> text)
    {
        All[key] = new Lazy<Node>(() =>
        {
            var before = _uses;
            var node = new Node();
            _uses = node.Uses;
            try { node.Text = text(); } finally { _uses = before; }
            return node;
        });
    }

    void Alias(string type, string member, string key)
    {
        if (!_named.TryGetValue(type + "::" + member, out var list)) _named[type + "::" + member] = list = new List<string>();
        list.Add(key);
    }

    // ------------------------------------------------------------ names

    readonly Dictionary<TypeDefinitionHandle, string> _def = new Dictionary<TypeDefinitionHandle, string>();
    readonly Dictionary<TypeDefinitionHandle, (List<TypeDefinitionHandle>, string)> _chain = new Dictionary<TypeDefinitionHandle, (List<TypeDefinitionHandle>, string)>();

    public string Def(TypeDefinitionHandle h) => _def.TryGetValue(h, out string n) ? n : _def[h] = ReadDef(h);

    string ReadDef(TypeDefinitionHandle h)
    {
        var t = M.GetTypeDefinition(h);
        var outer = t.GetDeclaringType();
        string name = M.GetString(t.Name);
        if (!outer.IsNil) return Def(outer) + "/" + name;
        string ns = M.GetString(t.Namespace);
        return ns.Length > 0 ? ns + "." + name : name;
    }

    public static string RefName(MetadataReader m, TypeReferenceHandle h)
    {
        var t = m.GetTypeReference(h);
        string name = m.GetString(t.Name);
        if (t.ResolutionScope.Kind == HandleKind.TypeReference) return RefName(m, (TypeReferenceHandle)t.ResolutionScope) + "/" + name;
        string ns = m.GetString(t.Namespace);
        return ns.Length > 0 ? ns + "." + name : name;
    }

    public string GetPrimitiveType(PrimitiveTypeCode c) => c.ToString();
    public string GetTypeFromDefinition(MetadataReader m, TypeDefinitionHandle h, byte k) { string n = Def(h); _uses.Add("type " + n); return n; }
    public string GetTypeFromReference(MetadataReader m, TypeReferenceHandle h, byte k) { _outside?.Add(h); return RefName(m, h); }
    public string GetTypeFromSpecification(MetadataReader m, object c, TypeSpecificationHandle h, byte k) => m.GetTypeSpecification(h).DecodeSignature(this, c);
    public string GetSZArrayType(string e) => e + "[]";
    public string GetArrayType(string e, ArrayShape s) => e + "[" + new string(',', s.Rank - 1) + "]";
    public string GetByReferenceType(string e) => e + "&";
    public string GetPointerType(string e) => e + "*";
    public string GetPinnedType(string e) => "pinned " + e;
    public string GetGenericTypeParameter(object c, int i) => "!" + i;
    public string GetGenericMethodParameter(object c, int i) => "!!" + i;
    public string GetFunctionPointerType(MethodSignature<string> s) => "fnptr" + Sig(s);
    public string GetModifiedType(string m, string u, bool required) => u + " mod " + m;

    public string GetGenericInstantiation(string g, ImmutableArray<string> a)
    {
        if (Types.ContainsKey(g))
        {
            if (!_arguments.TryGetValue(g, out var set)) _arguments[g] = set = new HashSet<string>();
            foreach (string x in a) if (Types.ContainsKey(x.Split('<')[0])) set.Add("type " + x.Split('<')[0]);
        }
        return g + "<" + string.Join(",", a) + ">";
    }

    static string Sig(MethodSignature<string> s) => s.ReturnType + "(" + string.Join(",", s.ParameterTypes) + ")" + s.GenericParameterCount;

    public string Name(EntityHandle h)
    {
        if (h.IsNil) return "nil";
        switch (h.Kind)
        {
            case HandleKind.TypeDefinition: return GetTypeFromDefinition(M, (TypeDefinitionHandle)h, 0);
            case HandleKind.TypeReference: return GetTypeFromReference(M, (TypeReferenceHandle)h, 0);
            case HandleKind.TypeSpecification: return GetTypeFromSpecification(M, null, (TypeSpecificationHandle)h, 0);
            case HandleKind.MethodDefinition:
            {
                var d = M.GetMethodDefinition((MethodDefinitionHandle)h);
                string n = Def(d.GetDeclaringType()) + "::" + M.GetString(d.Name) + Sig(d.DecodeSignature(this, null));
                _uses.Add("method " + n);
                return n;
            }
            case HandleKind.FieldDefinition:
            {
                var f = M.GetFieldDefinition((FieldDefinitionHandle)h);
                string n = Def(f.GetDeclaringType()) + "::" + M.GetString(f.Name) + ":" + f.DecodeSignature(this, null);
                _uses.Add("field " + n);
                return n;
            }
            case HandleKind.MemberReference:
            {
                var r = M.GetMemberReference((MemberReferenceHandle)h);
                string parent = Name(r.Parent), member = M.GetString(r.Name);
                string generic = parent.Split('<')[0];
                if (Types.ContainsKey(generic)) _uses.Add("named " + generic + "::" + member); // a member of one of our own generic types
                return parent + "::" + member + (r.GetKind() == MemberReferenceKind.Method ? Sig(r.DecodeMethodSignature(this, null)) : ":" + r.DecodeFieldSignature(this, null));
            }
            case HandleKind.MethodSpecification:
            {
                var s = M.GetMethodSpecification((MethodSpecificationHandle)h);
                return Name(s.Method) + "<" + string.Join(",", s.DecodeSignature(this, null)) + ">";
            }
            case HandleKind.StandaloneSignature: return "signature";
            default: return h.Kind.ToString();
        }
    }

    // ------------------------------------------------------------ content

    string AttributeType(CustomAttribute a)
    {
        string ctor = Name(a.Constructor);
        int end = ctor.IndexOf("::", StringComparison.Ordinal);
        return end < 0 ? ctor : ctor.Substring(0, end);
    }

    string Attributes(CustomAttributeHandleCollection list) => string.Join(";", list.Select(h => M.GetCustomAttribute(h))
        .Select(a => AttributeType(a) + " " + Convert.ToHexString(M.GetBlobBytes(a.Value))).OrderBy(x => x, StringComparer.Ordinal));

    /// The value of one attribute as text, "" without it.
    public string Attribute(CustomAttributeHandleCollection list, params string[] names)
    {
        var before = _uses;
        _uses = new HashSet<string>();
        try
        {
            foreach (var h in list)
            {
                var a = M.GetCustomAttribute(h);
                string n = AttributeType(a);
                if (Array.IndexOf(names, n) >= 0) return n + " " + Convert.ToHexString(M.GetBlobBytes(a.Value));
            }
            return "";
        }
        finally { _uses = before; }
    }

    string TypeText(TypeDefinitionHandle h)
    {
        var t = M.GetTypeDefinition(h);
        var s = new StringBuilder().Append((int)t.Attributes).Append(' ').Append(Name(t.BaseType)).Append(' ')
            .Append(string.Join(",", t.GetInterfaceImplementations().Select(i => Name(M.GetInterfaceImplementation(i).Interface)).OrderBy(x => x, StringComparer.Ordinal)))
            .Append(' ').Append(Attributes(t.GetCustomAttributes()));
        var layout = t.GetLayout();
        s.Append(' ').Append(layout.Size).Append('/').Append(layout.PackingSize);
        foreach (var fh in t.GetFields())
            if ((M.GetFieldDefinition(fh).Attributes & FieldAttributes.Static) == 0) s.Append('\n').Append(Name(fh)); // the memory layout, in order
        return s.ToString();
    }

    string FieldText(FieldDefinitionHandle h)
    {
        var f = M.GetFieldDefinition(h);
        f.DecodeSignature(this, null);
        string value = f.GetDefaultValue().IsNil ? "" : Convert.ToHexString(M.GetBlobBytes(M.GetConstant(f.GetDefaultValue()).Value));
        if ((f.Attributes & FieldAttributes.Static) != 0) _uses.Add("named " + Def(f.GetDeclaringType()) + "::.cctor");
        int rva = f.GetRelativeVirtualAddress();
        if (rva != 0) value += " data " + DataText(f, rva); // the values of an array written in the source
        return (int)f.Attributes + " " + Attributes(f.GetCustomAttributes()) + " " + value + " " + f.GetOffset();
    }

    string DataText(FieldDefinition f, int rva)
    {
        int size = 0;
        string type = f.DecodeSignature(this, null);
        if (Types.TryGetValue(type, out var h)) size = M.GetTypeDefinition(h).GetLayout().Size;
        else size = type == "Int64" || type == "UInt64" || type == "Double" ? 8 : type == "Int32" || type == "UInt32" || type == "Single" ? 4 : type == "Int16" || type == "UInt16" || type == "Char" ? 2 : 1;
        var block = _pe.GetSectionData(rva);
        return Convert.ToHexString(block.GetReader(0, Math.Min(size, block.Length)).ReadBytes(Math.Min(size, block.Length)));
    }

    string MethodText(MethodDefinitionHandle h)
    {
        var d = M.GetMethodDefinition(h);
        d.DecodeSignature(this, null);
        _uses.Add("type " + Def(d.GetDeclaringType()));
        return (int)d.Attributes + "|" + (int)d.ImplAttributes + "|" + Attributes(d.GetCustomAttributes()) + "|\n" + Body(d);
    }

    string Body(MethodDefinition d)
    {
        if (d.RelativeVirtualAddress == 0) return "";
        var b = _pe.GetMethodBody(d.RelativeVirtualAddress);
        byte[] il = b.GetILBytes();
        var t = new StringBuilder().Append(b.LocalVariablesInitialized).Append(' ');
        if (!b.LocalSignature.IsNil) t.Append(string.Join(",", M.GetStandaloneSignature(b.LocalSignature).DecodeLocalSignature(this, null)));
        t.Append('\n');
        // Short and long forms of an instruction are the same instruction; jump targets are written as instruction numbers.
        var at = new Dictionary<int, int>();
        var list = new List<(OpCode op, int arg, int next)>();
        for (int i = 0; i < il.Length;)
        {
            at[i] = list.Count;
            ushort c = il[i++];
            if (c == 0xFE) c = (ushort)(0xFE00 | il[i++]);
            OpCode op = Ops[c];
            int arg = i;
            switch (op.OperandType)
            {
                case OperandType.InlineNone: break;
                case OperandType.ShortInlineBrTarget: case OperandType.ShortInlineI: case OperandType.ShortInlineVar: i += 1; break;
                case OperandType.InlineVar: i += 2; break;
                case OperandType.InlineI8: case OperandType.InlineR: i += 8; break;
                case OperandType.InlineSwitch: i += 4 + 4 * BitConverter.ToInt32(il, i); break;
                default: i += 4; break;
            }
            list.Add((op, arg, i));
        }
        at[il.Length] = list.Count;
        foreach (var (op, arg, next) in list)
        {
            string name = op.Name;
            if (name.EndsWith(".s")) name = name.Substring(0, name.Length - 2);
            t.Append(name).Append(' ');
            switch (op.OperandType)
            {
                case OperandType.InlineNone: break;
                case OperandType.ShortInlineBrTarget: t.Append(at[next + (sbyte)il[arg]]); break;
                case OperandType.InlineBrTarget: t.Append(at[next + BitConverter.ToInt32(il, arg)]); break;
                case OperandType.InlineSwitch: for (int n = BitConverter.ToInt32(il, arg), k = 0; k < n; k++) t.Append(at[next + BitConverter.ToInt32(il, arg + 4 + 4 * k)]).Append(','); break;
                case OperandType.ShortInlineI: t.Append((sbyte)il[arg]); break;
                case OperandType.ShortInlineVar: t.Append(il[arg]); break;
                case OperandType.InlineVar: t.Append(BitConverter.ToUInt16(il, arg)); break;
                case OperandType.InlineI: t.Append(BitConverter.ToInt32(il, arg)); break;
                case OperandType.InlineString: t.Append('"').Append(M.GetUserString(MetadataTokens.UserStringHandle(BitConverter.ToInt32(il, arg) & 0xFFFFFF)).Replace('\n', ' ')).Append('"'); break;
                case OperandType.InlineI8: case OperandType.InlineR: case OperandType.ShortInlineR: t.Append(Convert.ToHexString(il, arg, next - arg)); break;
                default: t.Append(Name(MetadataTokens.EntityHandle(BitConverter.ToInt32(il, arg)))); break;
            }
            t.Append('\n');
        }
        foreach (var r in b.ExceptionRegions)
            t.Append(r.Kind).Append(at[r.TryOffset]).Append('-').Append(at[r.TryOffset + r.TryLength]).Append('>').Append(at[r.HandlerOffset]).Append('-')
             .Append(at[r.HandlerOffset + r.HandlerLength]).Append(r.CatchType.IsNil ? "" : Name(r.CatchType)).Append(r.Kind == ExceptionRegionKind.Filter ? "f" + at[r.FilterOffset] : "").Append('\n');
        return t.ToString();
    }

    /// Everything reachable from these members inside this assembly.
    public HashSet<string> Reach(IEnumerable<string> roots, Func<string, bool> follow = null)
    {
        var seen = new HashSet<string>(roots.Where(All.ContainsKey));
        var todo = new Stack<string>(seen);
        while (todo.Count > 0)
            foreach (string use in All[todo.Pop()].Value.Uses)
                foreach (string k in use.StartsWith("named ") ? (_named.TryGetValue(use.Substring(6), out var l) ? (IEnumerable<string>)l : Array.Empty<string>()) : new[] { use })
                    if (All.ContainsKey(k) && (follow == null || follow(k)) && seen.Add(k)) todo.Push(k);
        return seen;
    }

    // ------------------------------------------------------------ what a build stores outside the assembly

    /// The base chain, nearest first; the last one is the first type outside this assembly ("" for none).
    public (List<TypeDefinitionHandle> own, string outside) Chain(TypeDefinitionHandle h) => _chain.TryGetValue(h, out var c) ? c : _chain[h] = ReadChain(h);

    (List<TypeDefinitionHandle>, string) ReadChain(TypeDefinitionHandle h)
    {
        var own = new List<TypeDefinitionHandle>();
        for (int guard = 0; guard < 64; guard++)
        {
            own.Add(h);
            var b = M.GetTypeDefinition(h).BaseType;
            if (b.IsNil) return (own, "");
            if (b.Kind == HandleKind.TypeDefinition) { h = (TypeDefinitionHandle)b; continue; }
            string name = Quiet(() => Name(b));
            if (Types.TryGetValue(name.Split('<')[0], out var next)) { h = next; continue; } // a generic base type of our own
            return (own, name);
        }
        return (own, "?");
    }

    public T Quiet<T>(Func<T> f) { var before = _uses; _uses = new HashSet<string>(); try { return f(); } finally { _uses = before; } }

    /// Its base chain leaves the assembly at a type that is not System's: it may be a MonoBehaviour, ScriptableObject or a package's
    /// base class. Erring on the side of "maybe" only costs a full build.
    public bool MaybeUnityObject(TypeDefinitionHandle h)
    {
        string outside = Chain(h).outside;
        return outside.Length > 0 && !outside.StartsWith("System.", StringComparison.Ordinal);
    }

    public bool Storable(TypeDefinitionHandle h) => (M.GetTypeDefinition(h).Attributes & TypeAttributes.Serializable) != 0;

    static readonly string[] NeverStored =
    {
        "System.Object", "System.IntPtr", "System.UIntPtr", "System.Action", "System.Func`", "System.Predicate`", "System.Comparison`", "System.Nullable`",
        "System.ValueTuple", "System.Tuple", "System.Threading.", "System.Text.", "System.Diagnostics.", "System.Random", "System.Type", "System.Reflection.",
        "System.Collections.", "System.DateTime", "System.TimeSpan", "System.WeakReference", "System.IO.", "Object", "IntPtr", "UIntPtr", "TypedReference",
    };

    /// Does Unity store a field of this type (without [SerializeReference])? Unknown types count as stored. "" = no, else a text that also
    /// names what about the type matters.
    string Stored(string type)
    {
        if (type.StartsWith("System.Collections.Generic.List`1<") && type.EndsWith(">")) type = type.Substring(34, type.Length - 35);
        else if (type.EndsWith("[]")) type = type.Substring(0, type.Length - 2);
        if (type.EndsWith("]") || type.EndsWith("*") || type.EndsWith("&") || type.StartsWith("System.Collections.") || type.StartsWith("fnptr")) return "";
        if (Types.TryGetValue(type.Split('<')[0], out var h))
        {
            var t = M.GetTypeDefinition(h);
            if ((t.Attributes & TypeAttributes.Interface) != 0) return "";
            string outside = Chain(h).outside;
            if (outside == "System.Enum") return "enum " + string.Join(",", t.GetFields().Select(f => M.GetFieldDefinition(f)).Where(f => (f.Attributes & FieldAttributes.Static) == 0).Select(f => f.DecodeSignature(this, null)));
            if (outside == "System.MulticastDelegate") return "";
            if (MaybeUnityObject(h)) return "object";
            return Storable(h) ? (outside == "System.ValueType" ? "struct" : "class") : "";
        }
        return NeverStored.Any(n => type.StartsWith(n, StringComparison.Ordinal) && (n.EndsWith(".") || n.EndsWith("`") || type.Length == n.Length || type[n.Length] == '<' || type[n.Length] == '`')) ? "" : "x";
    }

    /// The fields Unity stores for a type, in order: name -> what lies in the data, a tab, and what else counts.
    public List<(string name, string text)> StoredFields(TypeDefinitionHandle h) => Quiet(() =>
    {
        var list = new List<(string, string)>();
        foreach (var fh in M.GetTypeDefinition(h).GetFields())
        {
            var f = M.GetFieldDefinition(fh);
            var a = f.Attributes;
            if ((a & (FieldAttributes.Static | FieldAttributes.Literal)) != 0) continue;
            bool asReference = Attribute(f.GetCustomAttributes(), "UnityEngine.SerializeReference") != "";
            bool asked = asReference || Attribute(f.GetCustomAttributes(), "UnityEngine.SerializeField") != "";
            bool isPublic = (a & FieldAttributes.FieldAccessMask) == FieldAttributes.Public && (a & (FieldAttributes.InitOnly | FieldAttributes.NotSerialized)) == 0;
            if (!asked && !isPublic) continue;
            string type = f.DecodeSignature(this, null), stored = asReference ? "reference" : Stored(type);
            if (stored == "") continue;
            list.Add((M.GetString(f.Name), type + " " + stored + "\t" + (asked && (a & FieldAttributes.NotSerialized) != 0 ? "!ns " : "")
                      + Attribute(f.GetCustomAttributes(), "UnityEngine.Serialization.FormerlySerializedAsAttribute")));
        }
        return list;
    });

    /// name -> how a stored field gets its default value: the constructor's instructions up to the one that sets it.
    public Dictionary<string, string> Defaults(TypeDefinitionHandle h)
    {
        var found = new Dictionary<string, string>();
        var t = M.GetTypeDefinition(h);
        var stored = new HashSet<string>(StoredFields(h).Select(f => f.name));
        if (stored.Count == 0) return found;
        string me = Def(h) + "::", super = Quiet(() => Name(t.BaseType)) + "::.ctor";
        foreach (var mh in t.GetMethods())
        {
            var d = M.GetMethodDefinition(mh);
            if (M.GetString(d.Name) != ".ctor") continue;
            var part = new List<string>();
            foreach (string line in All["method " + Quiet(() => Name(mh))].Value.Text.Split('\n').Skip(2))
            {
                if (line.StartsWith("call ") && line.Contains(super)) break; // what follows is the constructor's own body
                part.Add(line);
                if (!line.StartsWith("stfld " + me)) continue;
                string field = line.Substring(6 + me.Length).Split(':')[0];
                if (stored.Contains(field)) found[field] = string.Join("\n", part.Concat(part.SelectMany(Behind)));
                part.Clear();
            }
        }
        return found;
    }

    /// The local member an instruction uses, with its own content: a default taken from a static field or method.
    IEnumerable<string> Behind(string line)
    {
        int space = line.IndexOf(' ');
        if (space < 0 || line.StartsWith("stfld")) yield break;
        string name = line.Substring(space + 1);
        foreach (string k in new[] { "method " + name, "field " + name })
        {
            if (!All.TryGetValue(k, out var node)) continue;
            yield return node.Value.Text;
            string type = name.Substring(0, Math.Max(0, name.IndexOf("::", StringComparison.Ordinal)));
            if (k[0] == 'f' && _named.TryGetValue(type + "::.cctor", out var cctor)) foreach (string c in cctor) yield return All[c].Value.Text;
        }
    }

    public HashSet<string> BurstCode()
    {
        var types = new HashSet<string>();
        var roots = new List<string>();
        foreach (var p in Types)
        {
            var t = M.GetTypeDefinition(p.Value);
            if (Attribute(t.GetCustomAttributes(), BurstAttribute) != "") types.Add(p.Key);
            foreach (var mh in t.GetMethods())
                if (Attribute(M.GetMethodDefinition(mh).GetCustomAttributes(), BurstAttribute) != "") roots.Add("method " + Quiet(() => Name(mh)));
        }
        foreach (string type in types)
        {
            roots.Add("type " + type);
            var t = M.GetTypeDefinition(Types[type]);
            roots.AddRange(t.GetMethods().Select(x => "method " + Quiet(() => Name(x))));
            roots.AddRange(t.GetFields().Select(x => "field " + Quiet(() => Name(x))));
        }
        if (roots.Any(r => r.Contains('`')))
        {   // A generic job: which types it is made with is written where it is used, so everything must be read once.
            foreach (var node in All.Values) _ = node.Value;
            foreach (string type in types.Concat(_arguments.Keys.Where(k => types.Any(t => k.StartsWith(t + "/")))).Distinct().ToList())
                if (_arguments.TryGetValue(type, out var made))
                    foreach (string argument in made)
                    {
                        roots.Add(argument);
                        roots.AddRange(M.GetTypeDefinition(Types[argument.Substring(5)]).GetMethods().Select(x => "method " + Quiet(() => Name(x))));
                    }
        }
        return Reach(roots);
    }

    public string Order(TypeDefinitionHandle h)
    {
        foreach (var t in Chain(h).own)
        {
            string order = Attribute(M.GetTypeDefinition(t).GetCustomAttributes(), "UnityEngine.DefaultExecutionOrder");
            if (order != "") return order;
        }
        return "";
    }

    /// Methods that Unity itself runs while it builds, with what they use of their own type.
    public Dictionary<string, string> EditorHooks()
    {
        var found = new Dictionary<string, string>();
        foreach (var p in Types)
        {
            if (!MaybeUnityObject(p.Value) && !Storable(p.Value)) continue;
            var t = M.GetTypeDefinition(p.Value);
            bool always = Attribute(t.GetCustomAttributes(), "UnityEngine.ExecuteAlways", "UnityEngine.ExecuteInEditMode") != "";
            foreach (var mh in t.GetMethods())
            {
                string n = M.GetString(M.GetMethodDefinition(mh).Name);
                bool hook = n == "OnValidate" || n.EndsWith("OnBeforeSerialize") || n.EndsWith("OnAfterDeserialize") || always && (n == "Awake" || n == "OnEnable" || n == "Start");
                if (!hook) continue;
                string own = " " + p.Key + "::";
                var used = Reach(new[] { "method " + Quiet(() => Name(mh)) }, k => k.Contains(own) || k.Contains(" " + p.Key + "/"));
                found[p.Key + "." + n] = string.Join("\n", used.OrderBy(k => k, StringComparer.Ordinal).Select(k => k + "\n" + All[k].Value.Text));
            }
        }
        return found;
    }

    public List<string> RuntimeInit()
    {
        var list = new List<string>();
        foreach (var h in M.TypeDefinitions)
        {
            var t = M.GetTypeDefinition(h);
            foreach (var mh in t.GetMethods())
            {
                var method = M.GetMethodDefinition(mh);
                foreach (var ah in method.GetCustomAttributes())
                {
                    var a = M.GetCustomAttribute(ah);
                    if (Quiet(() => AttributeType(a)) != "UnityEngine.RuntimeInitializeOnLoadMethodAttribute") continue;
                    byte[] blob = M.GetBlobBytes(a.Value);
                    int load = blob.Length >= 6 ? BitConverter.ToInt32(blob, 2) : 0; // default: AfterSceneLoad
                    string ns = t.GetDeclaringType().IsNil ? M.GetString(t.Namespace) : "";
                    string name = Def(h);
                    list.Add("{\"nameSpace\":" + DllCheck.Json(ns) + ",\"className\":" + DllCheck.Json(ns.Length > 0 ? name.Substring(ns.Length + 1) : name) + ",\"methodName\":" + DllCheck.Json(M.GetString(method.Name)) + ",\"loadTypes\":" + load + "}");
                }
            }
        }
        list.Sort(StringComparer.Ordinal);
        return list;
    }

    // ------------------------------------------------------------ what it needs of other libraries

    /// "library|Type|member" of every reference into another library ("" = the type itself).
    public HashSet<string> References()
    {
        var all = new HashSet<string>(M.AssemblyReferences.Select(h => M.GetString(M.GetAssemblyReference(h).Name) + "||"));
        foreach (var h in M.TypeReferences) { string lib = Library(h); if (lib != "") all.Add(lib + "|" + RefName(M, h) + "|"); }
        foreach (var h in M.MemberReferences)
        {
            var r = M.GetMemberReference(h);
            if (r.Parent.Kind == HandleKind.TypeReference) { var p = (TypeReferenceHandle)r.Parent; if (Library(p) != "") all.Add(Library(p) + "|" + RefName(M, p) + "|" + M.GetString(r.Name)); }
            else if (r.Parent.Kind == HandleKind.TypeSpecification)
            {
                _outside = new List<TypeReferenceHandle>();
                string n = Quiet(() => Name(r.Parent));
                var seen = _outside;
                _outside = null;
                var made = seen.Where(x => n.StartsWith(RefName(M, x) + "<", StringComparison.Ordinal)).ToList();
                if (made.Count > 0 && Library(made[0]) != "") all.Add(Library(made[0]) + "|" + RefName(M, made[0]) + "|" + M.GetString(r.Name));
            }
        }
        return all;
    }

    string Library(TypeReferenceHandle h)
    {
        var scope = M.GetTypeReference(h).ResolutionScope;
        if (scope.Kind == HandleKind.TypeReference) return Library((TypeReferenceHandle)scope);
        return scope.Kind == HandleKind.AssemblyReference ? M.GetString(M.GetAssemblyReference((AssemblyReferenceHandle)scope).Name) : "";
    }
}

/// The libraries in a build's Managed folder: does a type or member exist there?
sealed class Libraries
{
    readonly string _folder;
    readonly Dictionary<string, Dll> _have = new Dictionary<string, Dll>();
    public Libraries(string folder) { _folder = folder; }

    Dll Get(string name)
    {
        if (_have.TryGetValue(name, out var d)) return d;
        string path = Path.Combine(_folder, name + ".dll");
        return _have[name] = File.Exists(path) ? new Dll(path) : null;
    }

    public bool Has(string reference)
    {
        string[] p = reference.Split('|');
        if (Get(p[0]) == null) return false;
        return p[1] == "" || Has(p[0], p[1], p[2], 0);
    }

    bool Has(string library, string type, string member, int depth)
    {
        Dll d = depth > 40 ? null : Get(library);
        if (d == null) return false;
        if (!d.Types.TryGetValue(type, out var h))
        {
            string top = type.Split('/')[0];
            foreach (var eh in d.M.ExportedTypes) // moved to another library
            {
                var e = d.M.GetExportedType(eh);
                if (e.Implementation.Kind != HandleKind.AssemblyReference) continue;
                string ns = d.M.GetString(e.Namespace), n = d.M.GetString(e.Name);
                if ((ns.Length > 0 ? ns + "." + n : n) == top) return Has(d.M.GetString(d.M.GetAssemblyReference((AssemblyReferenceHandle)e.Implementation).Name), type, member, depth + 1);
            }
            return false;
        }
        if (member == "") return true;
        var t = d.M.GetTypeDefinition(h);
        if (t.GetMethods().Any(m => d.M.GetString(d.M.GetMethodDefinition(m).Name) == member) || t.GetFields().Any(f => d.M.GetString(d.M.GetFieldDefinition(f).Name) == member)) return true;
        var b = t.BaseType;
        if (b.IsNil) return false;
        if (b.Kind == HandleKind.TypeReference)
        {
            var scope = d.M.GetTypeReference((TypeReferenceHandle)b).ResolutionScope;
            return scope.Kind != HandleKind.AssemblyReference || Has(d.M.GetString(d.M.GetAssemblyReference((AssemblyReferenceHandle)scope).Name), Dll.RefName(d.M, (TypeReferenceHandle)b), member, depth + 1);
        }
        string name = d.Name(b).Split('<')[0];
        return !d.Types.ContainsKey(name) || Has(library, name, member, depth + 1);
    }
}

static class DllCheck
{
    public static string Json(string s)
    {
        var sb = new StringBuilder("\"");
        foreach (char c in s)
        {
            if (c == '"' || c == '\\') sb.Append('\\').Append(c);
            else if (c < ' ') sb.Append("\\u").Append(((int)c).ToString("x4"));
            else sb.Append(c);
        }
        return sb.Append('"').ToString();
    }

    static string List(IEnumerable<string> items) => "[" + string.Join(",", items.OrderBy(x => x, StringComparer.Ordinal).Take(40).Select(Json)) + "]";

    static bool Generated(string type) => type.Contains('<');

    static int Main(string[] args)
    {
        if (args.Length == 3 && args[0] == "same") return Same(new Dll(args[1]), new Dll(args[2]));
        if (args.Length == 2 && args[0] == "stored") return StoredList(new Dll(args[1]));
        if (args.Length < 2) { Console.Error.WriteLine("usage: DllCheck <old.dll> <new.dll> [Managed folder] | same <a.dll> <b.dll>"); return 2; }
        var old = new Dll(args[0]);
        var now = new Dll(args[1]);

        var before = InData(old);
        var after = InData(now);
        var both = before.Union(after).Where(t => old.Types.ContainsKey(t) && now.Types.ContainsKey(t)).ToList();
        Func<Dll, string, string> shape = (d, t) =>
        {
            var h = d.Types[t];
            string outside = d.Chain(h).outside;
            return (d.Storable(h) ? "S" : "") + (outside == "System.ValueType" ? "V" : "") + d.Quiet(() => d.Name(d.M.GetTypeDefinition(h).BaseType)) + "\n" + string.Join("\n", d.StoredFields(h).Select(f => f.name + ":" + f.text));
        };
        var layout = both.Where(t => shape(old, t) != shape(now, t)).ToList();
        var defaults = new List<string>();
        foreach (string t in both.Except(layout))
        {
            var a = old.Defaults(old.Types[t]);
            var b = now.Defaults(now.Types[t]);
            defaults.AddRange(a.Keys.Union(b.Keys).Where(f => !a.TryGetValue(f, out var x) || !b.TryGetValue(f, out var y) || x != y).Select(f => t + "." + f));
        }
        Func<Dll, HashSet<string>> objects = d => new HashSet<string>(d.Types.Where(p => !Generated(p.Key) && d.MaybeUnityObject(p.Value)).Select(p => p.Key));
        var objectsBefore = objects(old);
        var objectsNow = objects(now);
        var removed = objectsBefore.Except(objectsNow).Concat(old.Types.Where(p => !Generated(p.Key) && old.Storable(p.Value) && !now.Types.ContainsKey(p.Key)).Select(p => p.Key)).Distinct();

        var hooksBefore = old.EditorHooks();
        var hooksNow = now.EditorHooks();
        var hooks = hooksBefore.Keys.Union(hooksNow.Keys).Where(k => old.Types.ContainsKey(k.Substring(0, Cut(k))) // a new type has no data yet
            && (!hooksBefore.TryGetValue(k, out var x) || !hooksNow.TryGetValue(k, out var y) || x != y));

        var burstBefore = old.BurstCode();
        var burstNow = now.BurstCode();
        var burst = burstBefore.Union(burstNow).Where(k => !burstBefore.Contains(k) || !burstNow.Contains(k) || old.All[k].Value.Text != now.All[k].Value.Text);
        var order = objectsNow.Where(t => now.Order(now.Types[t]) != (old.Types.TryGetValue(t, out var h) ? old.Order(h) : ""));
        var missing = new List<string>();
        if (args.Length > 2)
        {
            var libraries = new Libraries(args[2]);
            string self = now.M.GetString(now.M.GetAssemblyDefinition().Name) + "|";
            missing = now.References().Except(old.References()).Where(r => !r.StartsWith(self) && !libraries.Has(r)).Select(r => r.Trim('|').Replace("|", ": ")).ToList();
        }
        var initBefore = old.RuntimeInit();
        var initNow = now.RuntimeInit();
        Console.WriteLine("{\"layout\":" + List(layout) + ",\"defaults\":" + List(defaults) + ",\"added\":" + List(objectsNow.Except(objectsBefore)) + ",\"removed\":" + List(removed)
            + ",\"editorHooks\":" + List(hooks) + ",\"burst\":" + List(burst.Select(k => k.Substring(k.IndexOf(' ') + 1))) + ",\"burstMembers\":" + burstNow.Count + ",\"order\":" + List(order) + ",\"missing\":" + List(missing)
            + ",\"runtimeInitChanged\":" + (initBefore.SequenceEqual(initNow) ? "false" : "true") + ",\"runtimeInit\":[" + string.Join(",", initNow) + "]}");
        return 0;
    }

    /// Which types can lie in a scene, prefab or asset: Unity objects, [Serializable] types, and what they derive from.
    static HashSet<string> InData(Dll d) => new HashSet<string>(d.Types.Where(p => !Generated(p.Key) && (d.MaybeUnityObject(p.Value) || d.Storable(p.Value))).SelectMany(p => d.Chain(p.Value).own.Select(d.Def)));

    static int StoredList(Dll d)
    {
        Console.WriteLine("{" + string.Join(",", InData(d).OrderBy(t => t, StringComparer.Ordinal).Select(t => Json(t) + ":[" + string.Join(",", d.StoredFields(d.Types[t]).Select(f => "[" + Json(f.name) + "," + Json(f.text) + "]")) + "]")) + "}");
        return 0;
    }

    /// Where the type's name ends in "Type.Hook" (the hook may be an explicit interface method with dots of its own).
    static int Cut(string hook)
    {
        int at = hook.IndexOf(".UnityEngine.ISerializationCallbackReceiver.", StringComparison.Ordinal);
        return at > 0 ? at : hook.LastIndexOf('.');
    }

    static int Same(Dll a, Dll b)
    {
        var gone = a.All.Keys.Where(k => !b.All.ContainsKey(k)).ToList();
        var more = b.All.Keys.Where(k => !a.All.ContainsKey(k)).ToList();
        var other = a.All.Keys.Where(k => b.All.TryGetValue(k, out var v) && v.Value.Text != a.All[k].Value.Text).ToList();
        bool same = gone.Count + more.Count + other.Count == 0;
        Console.WriteLine((same ? "SAME" : "DIFFERENT") + ": " + a.All.Count + " and " + b.All.Count + " members; only in the first " + gone.Count + ", only in the second " + more.Count + ", other content " + other.Count);
        foreach (string k in gone.Take(4)) Console.WriteLine("  only first: " + k);
        foreach (string k in more.Take(4)) Console.WriteLine("  only second: " + k);
        foreach (string k in other.Take(4))
        {
            string[] p = a.All[k].Value.Text.Split('\n'), q = b.All[k].Value.Text.Split('\n');
            int i = 0;
            while (i < p.Length && i < q.Length && p[i] == q[i]) i++;
            Console.WriteLine("  other: " + k + "\n     1: " + (i < p.Length ? p[i] : "-") + "\n     2: " + (i < q.Length ? q[i] : "-"));
        }
        return same ? 0 : 1;
    }
}
