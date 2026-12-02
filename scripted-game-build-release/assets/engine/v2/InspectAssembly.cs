using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Mono.Cecil;

// Reads metadata only. --aot checks actual symbols in the selected original base.
public static class InspectAssembly {
    static readonly SortedSet<string> Requirements = new SortedSet<string>(StringComparer.Ordinal);
    static HashSet<string> Hot;
    static bool ValidateAot;
    static string AotDirectory;
    static void CheckType(TypeReference type) {
        if(!ValidateAot || type==null || type.IsGenericParameter) return;
        type=type.GetElementType();
        if(Hot.Contains(Owner(type)))return;
        if(!File.Exists(Path.Combine(AotDirectory,Owner(type)+".dll"))) { Requirements.Add("missing-assembly:"+Owner(type));return; }
        try { if(type.Resolve()==null) Requirements.Add("missing:"+Owner(type)+":"+type.FullName); }
        catch(AssemblyResolutionException) { Requirements.Add("missing-assembly:"+Owner(type)); }
        catch(ResolutionException) { Requirements.Add("missing:"+Owner(type)+":"+type.FullName); }
    }
    static string Owner(TypeReference type) {
        type=type.GetElementType();
        if(type.Scope is AssemblyNameReference a) return a.Name;
        if(type.Scope is ModuleDefinition m) return m.Assembly.Name.Name;
        return type.Scope == null ? "" : type.Scope.Name;
    }
    static void Type(TypeReference type) {
        if(type==null) return;
        CheckType(type);
        if(!Hot.Contains(Owner(type))) Requirements.Add("type:"+Owner(type)+":"+type.FullName);
        if(type is GenericInstanceType generic) {
            if(!Hot.Contains(Owner(type)))Requirements.Add("generic-owner:"+Owner(type));
            foreach(var argument in generic.GenericArguments) Type(argument);
        }
    }
    static string Abi(TypeReference type) {
        if(type is ByReferenceType byref) return "ref:"+Abi(byref.ElementType);
        if(type is PointerType pointer) return "ptr:"+Abi(pointer.ElementType);
        if(type.IsGenericParameter) return "generic:"+type.FullName;
        if(type.MetadataType==MetadataType.Void) return "void";
        return type.IsValueType ? type.MetadataType+":"+type.FullName : "object";
    }
    static string BridgeToken(TypeReference type, MethodReference method, int depth=0) {
        if(depth>16)return "?";
        if(type is GenericParameter parameter) {
            if(parameter.Type==GenericParameterType.Method && method is GenericInstanceMethod gm && parameter.Position<gm.GenericArguments.Count)
                return BridgeToken(gm.GenericArguments[parameter.Position],method,depth+1);
            if(parameter.Type==GenericParameterType.Type && method.DeclaringType is GenericInstanceType gt && parameter.Position<gt.GenericArguments.Count)
                return BridgeToken(gt.GenericArguments[parameter.Position],method,depth+1);
            return "?";
        }
        if(type is ByReferenceType || type is PointerType) return "u";
        try {
            if(type.IsValueType && type.Resolve()?.IsEnum==true)
                return BridgeToken(type.Resolve().Fields.Single(f=>f.Name=="value__").FieldType,method,depth+1);
        } catch(ResolutionException) {return "?";} catch(AssemblyResolutionException) {return "?";}
        switch(type.MetadataType) {
            case MetadataType.Void:return "v";
            case MetadataType.Boolean:case MetadataType.Byte:return "u1";
            case MetadataType.SByte:return "i1";
            case MetadataType.Int16:return "i2";
            case MetadataType.Char:case MetadataType.UInt16:return "u2";
            case MetadataType.Int32:return "i4";
            case MetadataType.UInt32:return "u4";
            case MetadataType.Int64:return "i8";
            case MetadataType.UInt64:return "u8";
            case MetadataType.Single:return "r4";
            case MetadataType.Double:return "r8";
            case MetadataType.IntPtr:return "i";
            case MetadataType.UIntPtr:return "u";
        }
        if(!type.IsValueType)return "u";
        // A hot-defined struct or unclosed generic layout is not native evidence.
        if(Hot.Contains(Owner(type)))return "?";
        string owner=Owner(type);
        string prefix=owner=="mscorlib" || owner.StartsWith("System.",StringComparison.Ordinal) || owner.StartsWith("UnityEngine.",StringComparison.Ordinal)?"":owner+":";
        if(type is GenericInstanceType generic) {
            var args=generic.GenericArguments.Select(a=>BridgeToken(a,method,depth+1)).ToArray();
            if(args.Any(a=>a=="?" || a.StartsWith("value:",StringComparison.Ordinal)))return "?";
            return "value:"+prefix+generic.ElementType.FullName+"<"+string.Join(",",args)+">";
        }
        return "value:"+prefix+type.FullName;
    }
    static void Member(MemberReference member, bool call=false) {
        if(member is TypeReference type) { Type(type);return; }
        if(member.DeclaringType==null) throw new InvalidDataException("Unclassified member reference: "+member.FullName);
        Type(member.DeclaringType);
        if(!Hot.Contains(Owner(member.DeclaringType))) Requirements.Add("member:"+Owner(member.DeclaringType)+":"+member.FullName);
        if(ValidateAot && !Hot.Contains(Owner(member.DeclaringType))) {
            try {
                if(member is MethodReference methodRef) {
                    if(methodRef.GetElementMethod().Resolve()==null) Requirements.Add("missing:"+Owner(member.DeclaringType)+":"+member.FullName);
                    if(call) {
                        string requirement="required-bridge:"+(methodRef.HasThis?"instance:":"static:")+Abi(methodRef.ReturnType)+"("+string.Join(",",methodRef.Parameters.Select(p=>Abi(p.ParameterType)))+")";
                        Requirements.Add(requirement);
                        var tokens=new List<string>{BridgeToken(methodRef.ReturnType,methodRef)};
                        if(methodRef.HasThis)tokens.Add("u");
                        tokens.AddRange(methodRef.Parameters.Select(p=>BridgeToken(p.ParameterType,methodRef)));
                        // A M2N slot alone does not establish generic method
                        // instantiation/sharing metadata. Retain prior evidence
                        // for existing uses; add no new proof for those targets.
                        if(methodRef is GenericInstanceMethod || methodRef.DeclaringType is GenericInstanceType)
                            tokens=new List<string>{"?"};
                        Requirements.Add("m2n-call:"+requirement+"\t"+string.Join("|",tokens));
                    }
                } else if(member is FieldReference fieldRef && fieldRef.Resolve()==null) Requirements.Add("missing:"+Owner(member.DeclaringType)+":"+member.FullName);
            } catch(AssemblyResolutionException) { Requirements.Add("missing-assembly:"+Owner(member.DeclaringType)); }
              catch(ResolutionException) { Requirements.Add("missing:"+Owner(member.DeclaringType)+":"+member.FullName); }
        }
        if(member is GenericInstanceMethod method) {
            // Diagnostic only; new generic uses do not imply a new base.
            if(!Hot.Contains(Owner(method.DeclaringType))) Requirements.Add("generic:"+Owner(method.DeclaringType)+":"+method.FullName);
            if(!Hot.Contains(Owner(method.DeclaringType))) Requirements.Add("generic-owner:"+Owner(method.DeclaringType));
            foreach(var argument in method.GenericArguments) Type(argument);
        }
    }
    static IEnumerable<TypeDefinition> Types(IEnumerable<TypeDefinition> values) {
        foreach(var type in values) { yield return type; foreach(var nested in Types(type.NestedTypes)) yield return nested; }
    }
    static bool IsManagedDelegateConstruction(Mono.Cecil.Cil.Instruction instruction,MethodReference target) {
        // ldftn/ldvirtftn is also the ordinary managed delegate constructor idiom.
        // Do not infer unmanaged callbacks from that opcode alone. Generic and
        // unresolved targets stay on the conservative function-pointer path.
        var next=instruction.Next;
        if(next==null || next.OpCode.Code!=Mono.Cecil.Cil.Code.Newobj ||
           !(next.Operand is MethodReference ctor) || ctor.Name!=".ctor" ||
           ctor.DeclaringType is GenericInstanceType || target is GenericInstanceMethod ||
           target.DeclaringType is GenericInstanceType || ctor.Parameters.Count!=2 ||
           ctor.Parameters[0].ParameterType.FullName!="System.Object" ||
           ctor.Parameters[1].ParameterType.FullName!="System.IntPtr")return false;
        try {
            var delegateType=ctor.DeclaringType.Resolve();var definition=target.Resolve();
            return delegateType?.BaseType?.FullName=="System.MulticastDelegate" && ctor.Resolve()!=null &&
                   definition!=null && definition.HasBody && !definition.IsPInvokeImpl && !definition.IsInternalCall &&
                   !definition.HasGenericParameters;
        } catch(ResolutionException) {return false;} catch(AssemblyResolutionException) {return false;}
    }
    public static int Main(string[] args) {
        try {
            if(args.Length<2) throw new ArgumentException("Usage: InspectAssembly <hotName,...> <dll>...");
            Hot=new HashSet<string>(args[0].Split(','),StringComparer.Ordinal);
            var resolver=new DefaultAssemblyResolver();
            ValidateAot=args.Any(a=>a.StartsWith("--aot=",StringComparison.Ordinal));
            AotDirectory=args.FirstOrDefault(a=>a.StartsWith("--aot=",StringComparison.Ordinal))?.Substring(6);
            foreach(string path in args.Where(a=>a.StartsWith("--aot=",StringComparison.Ordinal)))resolver.AddSearchDirectory(path.Substring(6));
            foreach(string file in args.Skip(1).Where(a=>!a.StartsWith("--aot=",StringComparison.Ordinal))) using(var module=ModuleDefinition.ReadModule(file,new ReaderParameters {AssemblyResolver=resolver})) {
                foreach(var type in module.GetTypeReferences()) Type(type);
                foreach(var member in module.GetMemberReferences()) Member(member);
                foreach(var type in Types(module.Types)) {
                    Type(type.BaseType);
                    foreach(var field in type.Fields) Type(field.FieldType);
                    foreach(var method in type.Methods) {
                        Type(method.ReturnType);foreach(var parameter in method.Parameters) Type(parameter.ParameterType);
                        Requirements.Add("bridge:"+(method.IsStatic?"static:":"instance:")+Abi(method.ReturnType)+"("+string.Join(",",method.Parameters.Select(p=>Abi(p.ParameterType)))+")");
                        foreach(var attribute in method.CustomAttributes)
                            if(attribute.AttributeType.FullName.Contains("MonoPInvokeCallback")) Requirements.Add("callback:"+method.FullName);
                        if(method.IsPInvokeImpl) Requirements.Add("pinvoke:"+method.FullName+":"+method.PInvokeInfo.Module.Name+":"+method.PInvokeInfo.EntryPoint);
                        if(method.HasBody) {
                            foreach(var instruction in method.Body.Instructions) {
                                if(instruction.Operand is MemberReference member) {
                                    var opcode=instruction.OpCode.Code;
                                    bool call=opcode==Mono.Cecil.Cil.Code.Call || opcode==Mono.Cecil.Cil.Code.Callvirt || opcode==Mono.Cecil.Cil.Code.Newobj;
                                    // Other metadata references still undergo symbol checks; a
                                    // function pointer is not silently treated as a M2N call.
                                    Member(member,call);
                                    if(call && member is MethodReference genericCall &&
                                       (genericCall is GenericInstanceMethod || genericCall.DeclaringType is GenericInstanceType)) {
                                        string key="required-bridge:"+(genericCall.HasThis?"instance:":"static:")+Abi(genericCall.ReturnType)+"("+string.Join(",",genericCall.Parameters.Select(p=>Abi(p.ParameterType)))+")";
                                        Requirements.Add("generic-callsite:"+key+"\t"+module.Assembly.Name.Name+"\t"+method.MetadataToken.ToUInt32().ToString("X8")+"\t"+instruction.Offset.ToString("X8")+"\t"+genericCall.FullName);
                                        if(opcode==Mono.Cecil.Cil.Code.Newobj) {
                                            TypeDefinition definition=null;try {definition=genericCall.DeclaringType.Resolve();}catch(ResolutionException){}catch(AssemblyResolutionException){}
                                            if(definition?.BaseType?.FullName=="System.MulticastDelegate")
                                                Requirements.Add("delegate-construction-site:"+genericCall.DeclaringType.FullName+"\t"+module.Assembly.Name.Name+"\t"+method.MetadataToken.ToUInt32().ToString("X8")+"\t"+instruction.Offset.ToString("X8")+"\t"+instruction.Previous);
                                        }
                                    }
                                    if((opcode==Mono.Cecil.Cil.Code.Ldftn || opcode==Mono.Cecil.Cil.Code.Ldvirtftn) && member is MethodReference pointer && !Hot.Contains(Owner(pointer.DeclaringType))) {
                                        if(ValidateAot && IsManagedDelegateConstruction(instruction,pointer)) {
                                            Member(pointer,true); // retained symbol + authenticated M2N ABI still required
                                            Requirements.Add("managed-delegate-target:"+Owner(pointer.DeclaringType)+":"+pointer.FullName);
                                        } else Requirements.Add("native-function-pointer:"+Owner(pointer.DeclaringType)+":"+pointer.FullName);
                                    }
                                }
                            }
                        }
                    }
                }
            }
            foreach(var value in Requirements) Console.WriteLine(value);
            return 0;
        } catch(Exception error) { Console.Error.WriteLine(error); return 1; }
    }
}
